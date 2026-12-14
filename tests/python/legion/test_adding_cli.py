import json
import os
import runpy
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stdout
from io import StringIO
from pathlib import Path
from types import ModuleType
from uuid import UUID

import pytest
from click.testing import CliRunner
import test_tools_index
from fake_cli import sample_listing
from ssh_fake import Workers, expected_options, main as fake_ssh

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
from legion.services.foundry import recipe
from legion.services.lifecycle import _catalog, _plugins
from legion.services.limits import AccountLimits, check_account
from legion.services.limits._bars import bars_lines
from legion.services.limits.limit_probes import LimitRow, Measurement, probe
from legion.services.repository import _repository
from legion.services.runs._entry import RunLayout, run_layout
from legion.services.runs._named_run import Launch, MemberCommand, RunRefusalError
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


def normalized(value: str, root: Path) -> str:
    return value.replace("\\\\", "/").replace("\\", "/").replace(root.as_posix(), "<tmp>").replace(Path(sys.executable).as_posix(), "<python>").replace(PLUGIN.as_posix(), "<plugin>")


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
    args = plan["args"]
    if session := plan.get("session"):
        assert UUID(session).version == 4
        args = [word.replace(session, "<session-uuid>") for word in args]
    return Launch(args=args, stdin=plan["stdin"] == "brief", mode="build", author=("Sample", "sample@example.test")), plan["fallback"]


@pytest.mark.parametrize("tool", CLIENTS)
@pytest.mark.parametrize("placement", ["local", "container", "ssh"])
@pytest.mark.usefixtures("client_environment")
def test_placement_goldens(tool: str, placement: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    os.environ.pop("PYTEST_CURRENT_TEST", None)
    home = tmp_path / "home"
    account = f"{tool}-sample"
    config = home / ".legion/agents" / account
    config.mkdir(parents=True)
    agent = Agent.model_validate({"id": account, "tool": tool, "configDir": str(config)})
    layout = run_layout(tmp_path / placement, TOKEN)
    directory = Path(layout.directory)
    Path(layout.inbox).mkdir(parents=True)

    if placement == "ssh" and tool == "copilot":
        write_settings(home, agent)
        refusals = {system: copilot_ssh_refusal(tool, system) for system in ("windows", "linux", "macos")}
        with pytest.raises(RunRefusalError) as refusal:
            _remote.worker_account(home, account)
        assert str(refusal.value) in refusals.values()
        snapshot = {"refusals": refusals, "launch": None, "probe": None}
    else:
        launch, fallback = member_plan(PLUGIN / "skills" / f"legion-{tool}", layout)
        snapshot = {"args": launch.args, "stdin": launch.stdin, "fallback": fallback}
        captured: list[dict[str, object]] = []
        if placement == "container":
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
                "launch": {"argv": child.command, "env": child.env},
                "stdin": launch.stdin,
                "fallback": fallback,
                "probe": {"transport": transport, "child": guest_probe["argv"]},
            }
        else:

            def process(words: list[str], *, env: dict[str, str], **_options: object) -> None:
                if placement == "ssh":
                    assert Path(words[0]).stem == "ssh"
                    separator = words.index("--")
                    assert words[1:separator] == expected_options(False)
                    words = words[separator + 1 :]
                captured.append({"argv": words, "env": env})
                raise ReachedProbeError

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
                    assert Path(words[0]).stem == "ssh"
                    assert words[1] == "-G"
                    output = StringIO()
                    with redirect_stdout(output):
                        code = fake_ssh(workers.state, words[1:])
                    return subprocess.CompletedProcess(words, code, output.getvalue().encode(), b"")

                monkeypatch.setattr(subprocess, "run", ssh_config)
                remote = Agent.model_validate({"id": account, "tool": tool, "worker": "ssh:sample-worker"})
                with pytest.raises(ReachedProbeError):
                    _remote_run.probe_account("sample-worker", "linux", TOKEN, remote, scratch, 20.0)
            (snapshot["probe"],) = captured

    path = GOLDENS / f"{tool}-{placement}.json"
    assert normalize_snapshot(snapshot, tmp_path) == json.loads(path.read_bytes())


@pytest.fixture
def packaged_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generator: ModuleType) -> Path:
    root = tmp_path / "source"
    plugin = root / "plugins/legion"
    shutil.copytree(PLUGIN, plugin, ignore=shutil.ignore_patterns("__pycache__", ".venv", "dist"))
    for name in ("install.sh", "install.ps1"):
        shutil.copyfile(REPO / name, root / name)
    (root / "tools").mkdir()
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    skill = plugin / "skills/legion-fixture"
    shutil.copytree(FIXTURES / skill.name, skill)
    result = CliRunner().invoke(generator.main)
    assert result.exit_code == 0, result.output
    return root


def test_fixture_generation_round_trip(packaged_fixture: Path, generator: ModuleType) -> None:
    plugin = packaged_fixture / "plugins/legion"
    generated = {path.relative_to(plugin).as_posix(): path.read_bytes() for path in plugin.rglob("*") if path.is_file()}
    baseline = {
        path.relative_to(PLUGIN).as_posix(): path.read_bytes() for path in PLUGIN.rglob("*") if path.is_file() and not {"__pycache__", ".venv", "dist"}.intersection(path.relative_to(PLUGIN).parts)
    }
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
    assert {path.relative_to(plugin).as_posix(): path.read_bytes() for path in plugin.rglob("*") if path.is_file()} == generated
    skill = (plugin / "skills/legion-fixture").resolve()
    assert skill.is_relative_to(packaged_fixture.resolve())
    shutil.rmtree(skill)
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert {path.relative_to(plugin).as_posix(): path.read_bytes() for path in plugin.rglob("*") if path.is_file()} == baseline


@pytest.fixture
def sample(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    assert (packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json").is_file()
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


@pytest.mark.parametrize(
    "placement",
    [
        pytest.param("local", marks=pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 9: expose local member launch at the launch boundary")),
        pytest.param("ssh", marks=pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 3: expose SSH worker member commands at the placement boundary")),
    ],
)
def test_member_command_boundary(placement: str, tmp_path: Path) -> None:
    # These services hand off to a supervisor. Their public preparation does not return the child command.
    command: object
    if placement == "local":
        agent = Agent.model_validate({"id": "codex-sample", "tool": "codex", "configDir": str(tmp_path)})
        command = _local_run.LocalRun(tmp_path, TOKEN).prepare(agent, tmp_path, tmp_path)
    else:
        agent = Agent.model_validate({"id": "codex-sample", "tool": "codex", "worker": "ssh:sample-worker"})
        command = _remote_run.RemoteRun("sample-worker", TOKEN, TOKEN, "linux").prepare(agent, tmp_path, tmp_path)
    if command is None:
        raise CapabilityGapError(f"{placement} preparation exposes no member argv or environment")
    assert isinstance(command, MemberCommand)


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
    monkeypatch.setattr(_repository, "code_root", lambda folder: folder)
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
