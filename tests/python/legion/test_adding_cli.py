import json
import os
import runpy
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from types import ModuleType
from uuid import UUID

import pytest
from click.testing import CliRunner
import test_tools_index
from fake_cli import sample_listing, write_shim
from ssh_fake import (
    Workers,
    expected_options,
    main as fake_ssh,
    seed_worker_identity,
    windows_executable,
)
from test_remote_side import PROTOCOL, archive
from waiting import eventually

from conftest import REPO
from legion.core import _validate
from legion.core._home import create_guardian, settings_path
from legion.core._pack import build_member_pack, build_pack, read_pack_sources
from legion.core._run import RunResult
from legion.core._settings_models import Agent, PersonalisationSettings, copilot_ssh_refusal
from legion.hook._hook import HookInput
from legion.services.accounts import _launch
from legion.services.accounts._account_command import account_command
from legion.services.channels import _overseer
from legion.services.dispatch import (
    _local_run,
    _remote_run,
    _tool_version,
)
from legion.services.dispatch._contained_run import guest_probe_words
from legion.services.dispatch._exchange import local_run_base
from legion.services.foundry import recipe
from legion.services.lifecycle import _catalog, _plugins
from legion.services.limits import AccountLimits, check_account
from legion.services.limits._bars import bars_lines
from legion.services.limits.limit_probes import LimitRow, Measurement, probe
from legion.services.repository import _repository
from legion.services.runs._entry import RunLayout, run_layout
from legion.services.runs._named_run import Launch, RunRefusalError
from legion.services.workers import _container, _remote

generator = test_tools_index.generator

PLUGIN = REPO / "plugins/legion"
FIXTURES = REPO / "tests/fixtures/tools"
GOLDENS = FIXTURES / "goldens"
CLIENTS = ("claude", "codex", "copilot")
TOKEN = "a" * 32
FOURTH = "fixture"
EXECUTABLE = "sample-cli"
FORMATS = json.loads((FIXTURES / "legion-fixture/formats.json").read_bytes())
SYSTEM_ENV = ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT")


def write_settings(home: Path, agent: Agent) -> None:
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [agent], "channels": []})
    path.write_text(settings.model_dump_json(by_alias=True, exclude_none=True), encoding="utf-8")


@pytest.fixture
def client_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Replace the input at the OS boundary so the snapshots contain only invented values.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in (*CLIENTS, EXECUTABLE):
        (bin_dir / name).touch()
    environment = {"PATH": str(bin_dir), "KEEP": "yes", "GH_CONFIG_DIR": str(tmp_path / "unselected"), "CODEX_THREAD_ID": "old-thread"}
    monkeypatch.setattr(os, "environ", environment)
    resolve = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, **options: str(bin_dir / name) if name in (*CLIENTS, EXECUTABLE) else resolve(name, **options))


def recording_cli(bin_dir: Path, tool: str, target: Path, probe_report: Path | None = None) -> Path:
    script = bin_dir / f"{tool}-record.py"
    executable = bin_dir / (f"{tool}.exe" if sys.platform == "win32" else tool)
    # The POSIX shim supplies the invoked name as its first argument.
    first = 1 if sys.platform == "win32" else 2
    script.write_text(
        f"import sys\nfrom pathlib import Path\nsys.path.insert(0, {str(Path(__file__).parent)!r})\n"
        f"from fake_cli import record_call\nargs = sys.argv[{first}:]\n"
        f"report = {str(probe_report) if probe_report else ''!r} if args[:1] == ['app-server'] else {str(target)!r}\n"
        f"record_call(Path(report), [{str(executable)!r}, *args])\n",
        encoding="utf-8",
    )
    if sys.platform == "win32":
        windows_executable(executable, [sys.executable, str(script)])
    else:
        write_shim(bin_dir, tool, script)
    return executable


def staged_input(repo: Path, git: Path, launch: Launch) -> tuple[str, bytes]:
    command = [str(git), "-C", str(repo)]
    subprocess.run([*command, "init", "--quiet", "--template="], env=os.environ, check=True, timeout=20)
    subprocess.run([*command, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "fixture"], env=os.environ, check=True, timeout=20)
    commit = subprocess.check_output([*command, "rev-parse", "HEAD"], env=os.environ, timeout=20).decode("ascii").strip()
    objects = subprocess.check_output([*command, "rev-list", "--objects", "-n", "1", commit], env=os.environ, timeout=20)
    pack = subprocess.check_output([*command, "pack-objects", "--stdout"], input=objects, env=os.environ, timeout=20)
    return commit, archive(("brief.md", b"sample"), ("input.pack", pack), ("launch.json", launch.model_dump_json().encode()), ("inbox/sample.txt", b"sample"))


def worker_call(home: Path, verb: str, *operands: str, payload: bytes = b"", interpreter: Path | None = None) -> bytes:
    source = (
        "import sys\nfrom pathlib import Path\nfrom legion.services.workers._remote import main\n"
        "if sys.argv[2]: sys.executable = sys.argv[2]\n"
        "raise SystemExit(main(sys.argv[3:], home=Path(sys.argv[1])))\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", source, str(home), str(interpreter or ""), verb, PROTOCOL, *operands],
        input=payload,
        capture_output=True,
        env=os.environ,
        timeout=40,
        check=False,
    )
    assert result.returncode == 0, result.stdout.decode(errors="replace") + result.stderr.decode(errors="replace")
    return result.stdout


def host_snapshot(tool: str, placement: str, agent: Agent, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    git_path = shutil.which("git")
    assert git_path is not None
    git = Path(git_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    system = {key: os.environ[key] for key in SYSTEM_ENV if key in os.environ}
    environment = {
        "PATH": os.pathsep.join((str(bin_dir), str(git.parent))),
        "HOME": str(home),
        "KEEP": "yes",
        "GH_CONFIG_DIR": str(tmp_path / "unselected"),
        "CODEX_THREAD_ID": "old-thread",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": str(tmp_path / "empty-git-config"),
        "TMPDIR": str(tmp_path),
        "TEMP": str(tmp_path),
        "TMP": str(tmp_path),
    }
    monkeypatch.setattr(os, "environ", environment | system)
    layout = run_layout(local_run_base(home) if placement == "local" else home / ".legion/run/remote", TOKEN)
    launch, fallback = member_plan(PLUGIN / "skills" / f"legion-{tool}", layout)
    repo = tmp_path / "source"
    repo.mkdir()
    probe_report = tmp_path / "worker-probe.json"
    executable = recording_cli(bin_dir, tool, Path(layout.report), probe_report)
    write_settings(home, agent)
    commit, payload = staged_input(repo, git, launch)
    identity = seed_worker_identity(home) if placement == "ssh" else ""
    if placement == "local":
        run = _local_run.LocalRun(home, TOKEN)
        run.stage(home, commit, BytesIO(payload))
        run.start(agent)
        eventually(lambda: run.state() == "finished", "local fake member to settle")
    else:
        assert worker_call(home, "stage", identity, TOKEN, commit, payload=payload).strip() == b"staged"
        assert worker_call(home, "start", identity, TOKEN, agent.id).strip() == b"started"
        eventually(lambda: worker_call(home, "state", identity, TOKEN).strip() == b"finished", "SSH fake member to settle")

    def recording(path: Path) -> dict[str, object]:
        data = json.loads(path.read_bytes())
        env = data["env"]
        for name in SYSTEM_ENV:
            if name in env:
                assert env.pop(name) == system[name]
        if "LC_CTYPE" in env:
            assert env.pop("LC_CTYPE") == "C.UTF-8"
        if sys.platform != "win32":
            for name in ("PWD", "SHLVL", "_"):
                env.pop(name, None)
        env["PATH"] = "|".join("<git-bin>" if entry == str(git.parent) else entry for entry in env["PATH"].split(os.pathsep))
        return data

    recorded = recording(Path(layout.report))
    if launch.session is not None:
        argv = recorded["argv"]
        assert isinstance(argv, list)
        recorded["argv"] = [arg.replace(launch.session, "<session-uuid>") for arg in argv]
    snapshot = {"launch": recorded, "stdin": launch.stdin, "fallback": fallback}
    if placement == "ssh":
        observer = recording_cli(bin_dir, "probe-reader", probe_report) if tool == "claude" else None
        worker_call(home, "probe", identity, agent.id, interpreter=observer)
        worker_probe = recording(probe_report)
        args = worker_probe["argv"]
        env = worker_probe["env"]
        assert isinstance(args, list)
        assert isinstance(env, dict)
        scratch = Path(env["GH_CONFIG_DIR"])
        assert scratch.parent == tmp_path
        assert scratch.name.startswith("legion-limits-")
        env["GH_CONFIG_DIR"] = "<probe-scratch>"
        if tool == "claude":
            assert float(args[3]) > 0
            args[3] = "<deadline>"
        snapshot["worker_probe"] = worker_probe

    capture_host_probe(tool, placement, agent, home, tmp_path, monkeypatch, executable, snapshot)
    return snapshot


def capture_host_probe(tool: str, placement: str, agent: Agent, home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, executable: Path, snapshot: dict[str, object]) -> None:
    captured: list[dict[str, object]] = []

    def process(words: list[str], *, env: dict[str, str], **_options: object) -> None:
        if placement == "ssh":
            assert Path(words[0]).stem == "ssh"
            separator = words.index("--")
            assert words[1:separator] == expected_options(False)
            words = words[separator + 1 :]
        captured.append({"argv": words, "env": env})
        raise ReachedProbeError

    # Keep the host transport inputs separate from the actual member process environment.
    bin_dir = executable.parent
    monkeypatch.setattr(os, "environ", {"PATH": str(bin_dir), "KEEP": "yes"})
    monkeypatch.setattr(shutil, "which", lambda name, **_options: str(executable) if name == tool else str(bin_dir / name) if name in ("ssh", "ssh.exe") else None)
    monkeypatch.setattr(subprocess, "Popen", process)
    monkeypatch.setattr(time, "monotonic", lambda: 0.0)
    scratch = tmp_path / "probe"
    if placement == "local":
        with pytest.raises(ReachedProbeError):
            probe(tool, account_command(agent, home), scratch, 20.0)
    else:
        workers = Workers(tmp_path)
        workers.on_path(monkeypatch)

        def ssh_config(words: list[str], **_options: object) -> subprocess.CompletedProcess[bytes]:
            assert words[1] == "-G"
            output = StringIO()
            with redirect_stdout(output):
                code = fake_ssh(workers.state, words[1:])
            return subprocess.CompletedProcess(words, code, output.getvalue().encode(), b"")

        monkeypatch.setattr(subprocess, "run", ssh_config)
        remote = Agent.model_validate({"id": agent.id, "tool": tool, "worker": "ssh:sample-worker"})
        with pytest.raises(ReachedProbeError):
            _remote_run.probe_account("sample-worker", "linux", TOKEN, remote, scratch, 20.0)
    (snapshot["probe"],) = captured


def normalized(value: str, root: Path) -> str:
    value = value.replace("\\\\", "/").replace("\\", "/").replace(root.as_posix(), "<tmp>").replace(Path(sys.executable).as_posix(), "<python>").replace(PLUGIN.as_posix(), "<plugin>")
    for name in (*CLIENTS, "probe-reader"):
        value = value.replace(f"<tmp>/bin/{name}.exe", f"<tmp>/bin/{name}")
    return value


def normalize_snapshot(value: object, root: Path) -> object:
    if isinstance(value, str):
        return normalized(value, root)
    if isinstance(value, dict):
        return {key: normalize_snapshot(item, root) for key, item in value.items()}
    if isinstance(value, list):
        return [normalize_snapshot(item, root) for item in value]
    return value


@pytest.mark.parametrize("tool", CLIENTS)
def test_pack_and_display_goldens(tool: str, tmp_path: Path) -> None:
    sources = read_pack_sources(tmp_path / "home", tmp_path / "repo", mode="Private")
    assert build_member_pack(tool).encode() == (GOLDENS / "member.md").read_bytes().replace(b"<tool>", tool.encode())
    assert normalized(build_pack(sources, tool=tool).text, tmp_path).encode() == (GOLDENS / "overseer.md").read_bytes().replace(b"<tool>", tool.encode())
    reading = AccountLimits(
        account=f"{tool}-sample",
        tool=tool,
        state="current",
        running=2,
        rows=[LimitRow(window=name, used=used) for name, used in (("session", "10%"), ("5h", "20%"), ("weekly", "30%"), ("7d", "40%"), ("included", "50%"))],
    )
    descriptor = _validate.load_tool_descriptor(tool)
    assert descriptor is not None
    assert descriptor.foundry is not None
    assert {"bars": bars_lines([reading]), "aliases": descriptor.foundry.aliases} == json.loads((GOLDENS / f"{tool}-display.json").read_bytes())


def member_plan(skill: Path, layout: RunLayout) -> tuple[Launch, str]:
    request = {"brief": str(layout.brief), "report": str(layout.report), "worktree": str(layout.repo), "run": str(layout.directory), "model": "sample-model", "resume": None}
    output = StringIO()
    with pytest.MonkeyPatch.context() as patch, redirect_stdout(output):
        patch.setattr(sys, "stdin", StringIO(json.dumps(request)))
        runpy.run_path(str(skill / "plan.py"), run_name="__main__")
    plan = json.loads(output.getvalue())
    session = plan.get("session")
    if session is not None:
        assert UUID(session).version == 4
    return Launch(args=plan["args"], stdin=plan["stdin"] == "brief", mode="build", author=("Sample", "sample@example.test"), session=session), plan["fallback"]


@pytest.mark.parametrize("tool", CLIENTS)
@pytest.mark.parametrize("placement", ["local", "container", "ssh"])
def test_placement_goldens(tool: str, placement: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    account = f"{tool}-sample"
    config = home / ".legion/agents" / account
    config.mkdir(parents=True)
    agent = Agent.model_validate({"id": account, "tool": tool, "configDir": str(config)})
    layout = run_layout(tmp_path / placement, TOKEN)
    directory = Path(layout.directory)

    if placement == "ssh" and tool == "copilot":
        write_settings(home, agent)
        refusals = {system: copilot_ssh_refusal(tool, system) for system in ("windows", "linux", "macos")}
        with pytest.raises(RunRefusalError) as refusal:
            _remote.worker_account(home, account)
        assert str(refusal.value) in refusals.values()
        snapshot = {"refusals": refusals, "launch": None, "probe": None}
    else:
        captured: list[dict[str, object]] = []
        if placement == "container":
            Path(layout.inbox).mkdir(parents=True)
            launch, fallback = member_plan(PLUGIN / "skills" / f"legion-{tool}", layout)
            monkeypatch.setattr(sys, "path", sys.path.copy())
            guest = runpy.run_path(str(PLUGIN / "containment/guest.py"))
            child = guest["member"](directory, tool, launch, grants={})
            monkeypatch.setattr(time, "time", lambda: 0.0)
            monkeypatch.setattr(time, "monotonic", lambda: 0.0)
            transport = guest_probe_words(agent, TOKEN, 0.4)
            monkeypatch.setattr(os, "execv", lambda program, argv: captured.append({"argv": [program, *argv]}))
            guest["probe"](transport[-2], transport[-1])
            (guest_probe,) = captured
            snapshot = {
                "launch": {"argv": [word.replace(launch.session, "<session-uuid>") for word in child.command] if launch.session else child.command, "env": child.env},
                "stdin": launch.stdin,
                "fallback": fallback,
                "probe": {"transport": transport, "child": guest_probe["argv"]},
            }
        else:
            snapshot = host_snapshot(tool, placement, agent, home, tmp_path, monkeypatch)

    path = GOLDENS / f"{tool}-{placement}.json"
    expected = json.loads(path.read_bytes())
    if sys.platform != "win32" and placement == "ssh" and tool != "copilot":
        for name in ("TEMP", "TMP", "USERPROFILE"):
            expected["launch"]["env"].pop(name)
    assert normalize_snapshot(snapshot, tmp_path) == expected


@pytest.fixture
def packaged_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generator: ModuleType) -> Path:
    root = tmp_path / "source"
    plugin = root / "plugins/legion"
    shutil.copytree(PLUGIN, plugin, ignore=shutil.ignore_patterns("__pycache__", ".venv", "dist"))
    for name in ("install.sh", "install.ps1"):
        shutil.copyfile(REPO / name, root / name)
    (root / "tools").mkdir()
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    skill = plugin / "skills/legion-fixture"
    shutil.copytree(FIXTURES / skill.name, skill)
    result = CliRunner().invoke(generator.main)
    assert result.exit_code == 0, result.output
    return root


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file() and not {"__pycache__", ".venv", "dist"}.intersection(path.relative_to(root).parts)}


def test_fixture_generation_round_trip(packaged_fixture: Path, generator: ModuleType) -> None:
    plugin = packaged_fixture / "plugins/legion"
    generated = tree(plugin)
    baseline = tree(PLUGIN)
    changed = {name for name in generated.keys() | baseline.keys() if generated.get(name) != baseline.get(name)}
    assert "tools.json" in changed
    assert all(
        name.startswith("skills/legion-fixture/") or name in {"tools.json", "hooks/hooks.json", "hooks/copilot-hooks.json"} or (name.startswith("schemas/") and name.endswith(".schema.json"))
        for name in changed
    )
    assert [entry.id for entry in _catalog.load_catalog(packaged_fixture, "release").tools] == [*CLIENTS, FOURTH]
    runner = CliRunner()
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert tree(plugin) == generated
    skill = (plugin / "skills/legion-fixture").resolve()
    assert skill.is_relative_to(packaged_fixture.resolve())
    shutil.rmtree(skill)
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert tree(plugin) == baseline


@pytest.fixture
def sample(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    skills = packaged_fixture / "plugins/legion/skills"
    installed = PLUGIN / "skills"
    assert (skills / "legion-fixture/tool.json").is_file()

    def fixture_path(path: Path) -> Path:
        return skills / path.relative_to(installed) if path.is_relative_to(installed) else path

    # Give the runtime's filesystem reads the real generated checkout without changing its package globals.
    is_file, glob, open_file = Path.is_file, Path.glob, Path.open
    monkeypatch.setattr(Path, "is_file", lambda path, *args, **kwargs: is_file(fixture_path(path), *args, **kwargs))
    monkeypatch.setattr(Path, "glob", lambda path, *args, **kwargs: glob(fixture_path(path), *args, **kwargs))
    monkeypatch.setattr(Path, "open", lambda path, *args, **kwargs: open_file(fixture_path(path), *args, **kwargs))
    profile = tmp_path / ".legion/agents/sample"
    profile.mkdir(parents=True)
    monkeypatch.setenv("SAMPLE_HOME", str(profile))
    return Agent.model_validate({"id": "sample", "tool": FOURTH, "configDir": str(profile)})


@pytest.mark.usefixtures("client_environment")
def test_fixture_prepares_local_member(sample: Agent, tmp_path: Path, packaged_fixture: Path) -> None:
    layout = run_layout(tmp_path / "local", TOKEN)
    launch, fallback = member_plan(packaged_fixture / "plugins/legion/skills/legion-fixture", layout)
    command = account_command(sample, tmp_path)
    assert command.words(launch.args) == [str(tmp_path / "bin" / EXECUTABLE), "work", "--brief", str(layout.brief)]
    assert command.environment()["SAMPLE_HOME"] == sample.config_dir
    assert fallback == f"{layout.report}.txt"


class CapabilityGapError(AssertionError):
    # A specific observed behavior scheduled to change.
    pass


class ReachedProbeError(Exception):
    # Stop at the probe process boundary.
    pass


@contextmanager
def gap(error_type: type[Exception], *messages: str) -> Iterator[None]:
    try:
        yield
    except error_type as error:
        if str(error) not in messages:
            raise
        raise CapabilityGapError(str(error)) from error


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 2: use the packaged catalog for both context packs")
def test_catalog(sample: Agent, tmp_path: Path) -> None:
    sources = read_pack_sources(tmp_path, tmp_path, mode="Private")
    for render in (lambda: build_member_pack(sample.tool), lambda: build_pack(sources, tool=sample.tool).text):
        with gap(ValueError, "Context pack requires a valid tool", "Context pack requires a valid tool and channel kind"):
            pack = render()
        assert "`legion-fixture`" in pack


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 3: probe the descriptor executable")
@pytest.mark.usefixtures("client_environment")
def test_eligibility(sample: Agent, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_tool_version, "run_command", lambda *_args, **_options: RunResult(exit_code=0, output="Sample Studio 1.2.3\n", error="", timed_out=False))
    version = _tool_version.host_tool_version(sample.tool)
    if version is None:
        raise CapabilityGapError("the version check looks up the ID instead of the executable")
    assert version == "1.2.3"


@pytest.mark.parametrize(
    "tool",
    [FOURTH, pytest.param("codex", marks=pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 4: clear reserved identity across clients"))],
)
@pytest.mark.usefixtures("client_environment")
def test_isolation(tool: str, sample: Agent, tmp_path: Path) -> None:
    command = account_command(sample.model_copy(update={"tool": tool}), tmp_path)
    environment = command.environment({"SaMpLe_LoGiN_OLD": "decoy", "KEEP": "yes"})
    assert environment["KEEP"] == "yes"
    if tool != FOURTH and environment.get("SaMpLe_LoGiN_OLD") == "decoy":
        raise CapabilityGapError("another client's launch inherited the sample login variable")
    assert "SaMpLe_LoGiN_OLD" not in environment
    if tool == FOURTH:
        assert Path(environment["SAMPLE_LOGIN_DIR"]).is_dir()
        assert command.program.name == EXECUTABLE


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 5: prepare the profile from its skill format")
def test_profile(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    account = sample.model_copy(update={"worker": "container"})
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    folder = _container.prepare_container_profile(tmp_path, account)
    ini = folder / "profile.ini"
    if not ini.exists():
        raise CapabilityGapError("the profile directory is created without the sample INI")
    assert ini.read_text(encoding="utf-8") == "[workspace]\nlogin_store=file\n"


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 6: establish account identity before a quota call")
def test_identity(sample: Agent, tmp_path: Path) -> None:
    deadlines: list[float] = []

    def quota(deadline: float) -> Measurement:
        deadlines.append(deadline)
        return Measurement(rows=[LimitRow(window="session", used="25%")], observed_at=1.0, blocks={})

    result = check_account(tmp_path, sample, guest_probe=quota)
    if deadlines:
        raise CapabilityGapError("requested quota without verified sign-in")
    assert result.state == "unknown"


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 7: load the packaged quota reader")
@pytest.mark.usefixtures("client_environment")
def test_limits(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = account_command(sample, tmp_path)
    reached: list[list[str]] = []

    def capture(words: list[str], **_options: object) -> None:
        reached.append(words)
        raise ReachedProbeError

    monkeypatch.setattr(subprocess, "Popen", capture)
    with gap(ValueError, "unknown limits tool"), pytest.raises(ReachedProbeError):
        probe(sample.tool, command, tmp_path, time.monotonic() + 20.0)
    assert reached == [command.words(["meter", "--json"])]


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 8: select the provider recipe from the packaged skill")
def test_provider(sample: Agent) -> None:
    with gap(KeyError, repr(FOURTH)):
        provider = recipe(sample)
    assert callable(provider.launch)


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 9: recognize the interactive alias declared by the skill")
@pytest.mark.usefixtures("client_environment")
def test_modes(sample: Agent, tmp_path: Path) -> None:
    class ReachedChildError(Exception):
        pass

    def before_start(environment: dict[str, str]) -> None:
        assert environment.get("LEGION_LAUNCH_ID")
        raise ReachedChildError

    with gap(KeyError, repr(FOURTH)), pytest.raises(ReachedChildError):
        _launch.run_account_result(sample, ["studio"], tmp_path, before_start=before_start)


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 10: read the skill's conversation field")
def test_conversation() -> None:
    event = HookInput.from_json(json.dumps(FORMATS["event"]))
    if event.session is None:
        raise CapabilityGapError("the startup reader only sees session_id")
    assert event.session == FORMATS["event"]["room"]


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 11: reopen the exact opaque overseer session")
def test_resume(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path
    repo = tmp_path / "repo"
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    (repo / _repository.GUARDIAN_FILE).write_text("sample\n", encoding="utf-8")
    create_guardian(home, "sample", "# Sample\n")
    write_settings(home, sample)
    session = FORMATS["event"]["room"]
    _overseer.save_last(repo, home, _overseer.LastLaunch(account=sample.id, guardian="sample", session=session))
    git = shutil.which("git")
    assert git is not None
    subprocess.run([git, "-C", str(repo), "init", "--quiet", "--template="], check=True, timeout=20)
    captured: list[_overseer.Launch] = []

    def start(_repo: Path, launch: _overseer.Launch, **_options: object) -> int:
        captured.append(launch)
        return 0

    monkeypatch.setattr(_overseer, "start_launch", start)
    assert _overseer.run(repo, home, no_channel=True) == 0
    (launch,) = captured
    assert launch.saved is not None
    if launch.saved.session == "" and launch.arguments[:1] == ["studio"]:
        raise CapabilityGapError("the overseer discards the fixture's saved session")
    assert launch.arguments[:2] == ["reopen", session]


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 12: read a nested marketplace listing through the skill")
def test_discovery(sample: Agent, packaged_fixture: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _catalog.catalog_tool(_catalog.load_catalog(packaged_fixture, "release"), sample.tool)
    installed_folder = Path(sample.config_dir) / "extensions/legion"
    installed_folder.mkdir(parents=True)
    (installed_folder / "plugin.json").write_text('{"name":"legion","version":"1.2.3"}', encoding="utf-8")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(packaged_fixture))

    def listing(program: str, args: list[str], **_options: object) -> RunResult:
        assert Path(program).name == EXECUTABLE
        output = StringIO()
        with redirect_stdout(output):
            code = sample_listing(args)
        return RunResult(exit_code=code, output=output.getvalue(), error="", timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", listing)
    with gap(_plugins.PluginError, "fixture plugin listing returned invalid JSON"):
        installed = _plugins.registered_copy(entry, Path(sample.config_dir))
    assert installed == ("1.2.3", installed_folder)
