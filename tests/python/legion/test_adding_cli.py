import json
import os
import shutil
import subprocess
import sys
from contextlib import nullcontext
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import ModuleType, SimpleNamespace
from uuid import UUID

import pytest
from click.testing import CliRunner
import test_tools_index

from conftest import REPO
from legion.core import _skill_limits, _validate
from legion.core._home import settings_path
from legion.core._pack import build_member_pack, build_pack, read_pack_sources
from legion.core._run import RunResult
from legion.core._settings_models import Agent, PersonalisationSettings, copilot_ssh_refusal
from legion.hook._hook import HookInput
from legion.services.accounts import _launch
from legion.services.accounts._account_command import account_command
from legion.services.channels import _overseer
from legion.services.dispatch import (
    _admit,
    _local_run,
    _remote_run,
    _tool_version,
)
from legion.services.dispatch._admit import Request, _plan
from legion.services.dispatch._contained_run import guest_probe_words
from legion.services.foundry import recipe
from legion.services.lifecycle import _catalog, _plugins
from legion.services.limits import AccountLimits, check_account
from legion.services.limits._bars import bars_lines
from legion.services.limits.limit_probes import LimitRow, _shared
from legion.services.runs._entry import RunLayout, run_layout
from legion.services.runs._named_run import Launch, RunRefusalError
from legion.services.workers import _container, _remote, _ssh

generator = test_tools_index.generator

PLUGIN = REPO / "plugins/legion"
FIXTURES = REPO / "tests/fixtures/tools"
GOLDENS = FIXTURES / "goldens"
CLIENTS = ("claude", "codex", "copilot")
TOKEN = "a" * 32
FOURTH = "fixture"
EXECUTABLE = "sample-cli"
SESSION = "room:blue/17"


def write_settings(home: Path, agent: Agent) -> None:
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(settings(agent).model_dump_json(by_alias=True, exclude_none=True), encoding="utf-8")


def settings(agent: Agent) -> PersonalisationSettings:
    return PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [agent], "channels": []})


def words_and_environment(words: str | list[str], environment: dict[str, str]) -> dict[str, object]:
    return {"argv": words, "env": environment}


@pytest.fixture(scope="module")
def guest() -> ModuleType:
    spec = spec_from_file_location("fixture_guest", PLUGIN / "containment/guest.py")
    assert spec is not None
    assert spec.loader is not None
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def client_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Replace the input at the OS boundary so the snapshots contain only invented values.
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name in (*CLIENTS, EXECUTABLE, "ssh"):
        (bin_dir / name).touch()
    environment = {"PATH": str(bin_dir), "KEEP": "yes", "GH_CONFIG_DIR": str(tmp_path / "unselected"), "CODEX_THREAD_ID": "old-thread"}
    monkeypatch.setattr(os, "environ", environment)
    monkeypatch.setattr(shutil, "which", lambda name, **_options: str(bin_dir / name.removesuffix(".exe")) if name.removesuffix(".exe") in (*CLIENTS, EXECUTABLE, "ssh") else None)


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


def member_plan(agent: Agent, home: Path, layout: RunLayout) -> tuple[Launch, str]:
    request = Request.model_validate(
        {"id": "sample-run", "account": agent.id, "mode": "build", "brief": home / "task.md", "report": home / "report.md", "repo": home, "worktree": home, "intent": "normal", "model": "sample-model"}
    )
    plan = _plan(agent, request, None, layout)
    if plan.session is not None:
        assert UUID(plan.session).version == 4
        plan.args = [word.replace(plan.session, "<session-uuid>") for word in plan.args]
    return Launch(args=plan.args, stdin=plan.stdin == "brief", mode="build", author=("Sample", "sample@example.test")), plan.fallback


@pytest.mark.integration
@pytest.mark.parametrize("tool", CLIENTS)
@pytest.mark.parametrize("placement", ["local", "container", "ssh"])
@pytest.mark.usefixtures("client_environment")
def test_placement_goldens(tool: str, placement: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, guest: ModuleType) -> None:
    os.environ.pop("PYTEST_CURRENT_TEST", None)
    home = tmp_path / "home"
    account = f"{tool}-sample"
    config = home / ".legion/agents" / account
    config.mkdir(parents=True)
    agent = Agent.model_validate({"id": account, "tool": tool, "configDir": str(config)})
    write_settings(home, agent)
    layout = run_layout(tmp_path / placement, TOKEN)
    directory = Path(layout.directory)
    Path(layout.inbox).mkdir(parents=True)

    if placement == "ssh" and tool == "copilot":
        refusals = {system: copilot_ssh_refusal(tool, system) for system in ("windows", "linux", "macos")}
        with pytest.raises(RunRefusalError) as refusal, _remote._context(home).member_scope(directory, account):
            pytest.fail("refused account reached member preparation")
        assert str(refusal.value) in refusals.values()
        with pytest.raises(RunRefusalError, match="Copilot sign-in storage"):
            _remote._account(home, "probe", account)
        snapshot = {"refusals": refusals, "launch": None, "probe": None}
    else:
        launch, fallback = member_plan(agent, home, layout)
        if placement == "container":
            child = guest.member(directory, tool, launch, grants={})
            # Use one fixed wall/monotonic offset and capture exec without starting a guest or tool.
            monkeypatch.setattr(_shared.time, "time", lambda: 1000.0)
            monkeypatch.setattr(_shared.time, "monotonic", lambda: 10.0)
            transport = guest_probe_words(agent, TOKEN, 20.0)
            calls: list[list[str]] = []
            monkeypatch.setattr(os, "execv", lambda program, argv: calls.append([program, *argv]))
            guest.probe(transport[-2], transport[-1])
            assert len(calls) == 1
            probe = {"transport": transport, "child": calls[0]}
        else:
            context = _local_run._context(home) if placement == "local" else _remote._context(home)
            with context.member_scope(directory, account) as prepare:
                child = prepare(launch)
            if placement == "ssh" and sys.platform == "win32":
                assert child.env.pop("USERPROFILE") == child.env["HOME"]
            command = account_command(agent, home)
            config_env = _skill_limits.load_limits(tool).CONFIG_ENV
            scratch = tmp_path / "probe"
            if placement == "ssh":
                captured: list[dict[str, object]] = []

                def own(words: list[str], *, env: dict[str, str], **_options: object) -> None:
                    captured.append(words_and_environment(words, env))
                    raise ReachedProbeError

                monkeypatch.setattr(_remote._lifetime, "own", own)
                monkeypatch.setattr(_remote, "tempfile", SimpleNamespace(TemporaryDirectory=lambda **_options: nullcontext(scratch)))
                monkeypatch.setattr(_remote.time, "monotonic", lambda: -10.0)
                with pytest.raises(ReachedProbeError):
                    _remote._probe_account(tool, config_env, config, _remote.AccountCommand(command.program, command.prefix, {config_env: str(config)}, home=home))
                (worker_probe,) = captured
                captured.clear()

                def stdio(_tool: str, words: list[str], env: dict[str, str], *_args: object, **_options: object) -> None:
                    captured.append(words_and_environment(words, env))
                    raise ReachedProbeError

                monkeypatch.setattr(_ssh, "_run_process", lambda call, *_args, **_options: subprocess.CompletedProcess(call.command, 0, b"", b""))
                monkeypatch.setattr(_remote_run, "probe_stdio", stdio)
                remote = Agent.model_validate({"id": account, "tool": tool, "worker": "ssh:sample-worker"})
                with pytest.raises(ReachedProbeError):
                    _remote_run.probe_account("sample-worker", "linux", TOKEN, remote, scratch, 20.0)
                (ssh_probe,) = captured
                probe = {"ssh": ssh_probe, "worker": worker_probe}
            else:
                probe = words_and_environment(_shared.probe_words(tool, command, 20.0), _shared.probe_account_environment(command, config_env, scratch))
        snapshot = {"launch": words_and_environment(child.command, child.env), "stdin": launch.stdin, "fallback": fallback, "probe": probe}

    path = GOLDENS / f"{tool}-{placement}.json"
    rendered = "{\n" + ",\n".join(f"  {json.dumps(key)}: {json.dumps(normalize_snapshot(value, tmp_path), ensure_ascii=False, sort_keys=True)}" for key, value in snapshot.items()) + "\n}\n"
    assert rendered.encode() == path.read_bytes()


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file()}


@pytest.fixture
def packaged_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generator: ModuleType) -> Path:
    root = tmp_path / "source"
    plugin = root / "plugins/legion"
    shutil.copytree(PLUGIN, plugin, ignore=shutil.ignore_patterns("__pycache__", ".venv", "dist"))
    for name in ("install.sh", "install.ps1"):
        shutil.copyfile(REPO / name, root / name)
    (root / "tools").mkdir()
    monkeypatch.setattr(generator, "PLUGIN_ROOT", plugin)
    for module in (_admit, _validate, _catalog, _skill_limits):
        monkeypatch.setattr(module, "PLUGIN_ROOT", plugin)
    skill = plugin / "skills/legion-fixture"
    shutil.copytree(FIXTURES / skill.name, skill)
    result = CliRunner().invoke(generator.main)
    assert result.exit_code == 0, result.output
    return root


def test_fixture_generation_round_trip(packaged_fixture: Path, generator: ModuleType) -> None:
    plugin = packaged_fixture / "plugins/legion"
    generated = tree(plugin)
    baseline = {name: contents for name, contents in tree(PLUGIN).items() if "__pycache__" not in name and not name.startswith((".venv/", "dist/"))}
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
    assert (packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json").is_file()
    profile = tmp_path / ".legion/agents/sample"
    profile.mkdir(parents=True)
    monkeypatch.setenv("SAMPLE_HOME", str(profile))
    return Agent.model_validate({"id": "sample", "tool": FOURTH, "configDir": str(profile)})


@pytest.mark.integration
@pytest.mark.usefixtures("client_environment")
def test_fixture_prepares_local_member(sample: Agent, tmp_path: Path) -> None:
    write_settings(tmp_path, sample)
    layout = run_layout(tmp_path / "local", TOKEN)
    launch, fallback = member_plan(sample, tmp_path, layout)
    with _local_run._context(tmp_path).member_scope(Path(layout.directory), sample.id) as prepare:
        child = prepare(launch)
    assert child.command == [str(tmp_path / "bin" / EXECUTABLE), "work", "--brief", str(layout.brief)]
    assert child.env["SAMPLE_HOME"] == sample.config_dir
    assert child.env["LEGION_TASK"] == str(layout.brief)
    assert fallback == f"{layout.report}.txt"


class CapabilityGapError(AssertionError):
    # A specific observed behavior scheduled to change.
    pass


class ReachedProbeError(Exception):
    # Stop at the probe process boundary.
    pass


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 2: use the packaged catalog for both context packs")
def test_catalog(sample: Agent, tmp_path: Path) -> None:
    sources = read_pack_sources(tmp_path, tmp_path, mode="Private")
    for render in (lambda: build_member_pack(sample.tool), lambda: build_pack(sources, tool=sample.tool).text):
        try:
            pack = render()
        except ValueError as error:
            if str(error) not in {"Context pack requires a valid tool", "Context pack requires a valid tool and channel kind"}:
                raise
            raise CapabilityGapError(str(error)) from error
        assert "`legion-fixture`" in pack


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 3: probe the descriptor executable")
@pytest.mark.usefixtures("client_environment")
def test_eligibility(sample: Agent, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_tool_version, "run_command", lambda *_args, **_options: RunResult(exit_code=0, output="Sample Studio 1.2.3\n", error="", timed_out=False))
    version = _tool_version.host_tool_version(sample.tool)
    if version is None:
        raise CapabilityGapError("the version check looks up the ID instead of the executable")
    assert version == "1.2.3"


@pytest.mark.usefixtures("client_environment")
def test_isolation(sample: Agent, tmp_path: Path) -> None:
    command = account_command(sample, tmp_path)
    environment = command.environment({"SaMpLe_LoGiN_OLD": "decoy", "KEEP": "yes"})
    assert environment["KEEP"] == "yes"
    assert "SaMpLe_LoGiN_OLD" not in environment
    assert Path(environment["SAMPLE_LOGIN_DIR"]).is_dir()
    assert command.program.name == EXECUTABLE


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 4: clear reserved identity across clients")
@pytest.mark.usefixtures("client_environment")
def test_cross_client_isolation(sample: Agent, tmp_path: Path) -> None:
    command = account_command(sample.model_copy(update={"tool": "codex"}), tmp_path)
    environment = command.environment({"SaMpLe_LoGiN_OLD": "decoy", "KEEP": "yes"})
    assert environment["KEEP"] == "yes"
    if environment.get("SaMpLe_LoGiN_OLD") == "decoy":
        raise CapabilityGapError("another client's launch inherited the sample login variable")
    assert "SaMpLe_LoGiN_OLD" not in environment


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
    def unexpected_quota(_deadline: float) -> _shared.Measurement:
        raise CapabilityGapError("requested quota without verified sign-in")

    result = check_account(tmp_path, sample, guest_probe=unexpected_quota)
    assert result.state == "unknown"


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 7: load the packaged quota reader")
@pytest.mark.usefixtures("client_environment")
def test_limits(sample: Agent, tmp_path: Path) -> None:
    command = account_command(sample, tmp_path)
    try:
        argv = _shared.probe_words(sample.tool, command, 20.0)
    except ValueError as error:
        if str(error) != "unknown limits tool":
            raise
        raise CapabilityGapError(str(error)) from error
    assert argv == command.words(["meter", "--json"])


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 8: select the provider recipe from the packaged skill")
def test_provider(sample: Agent) -> None:
    try:
        provider = recipe(sample)
    except KeyError as error:
        if error.args != (FOURTH,):
            raise
        raise CapabilityGapError("sample skill has no entry in the provider registry") from error
    assert callable(provider.launch)


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 9: recognize the interactive alias declared by the skill")
@pytest.mark.usefixtures("client_environment")
def test_modes(sample: Agent, tmp_path: Path) -> None:
    class ReachedChildError(Exception):
        pass

    def before_start(environment: dict[str, str]) -> None:
        assert environment.get("LEGION_LAUNCH_ID")
        raise ReachedChildError

    try:
        with pytest.raises(ReachedChildError):
            _launch.run_account_result(sample, ["studio"], tmp_path, before_start=before_start)
    except KeyError as error:
        if error.args != (FOURTH,):
            raise
        raise CapabilityGapError("interactive modes are indexed by the three built-in IDs") from error


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 10: read the skill's conversation field")
def test_conversation() -> None:
    event = HookInput.from_json(json.dumps({"hook_event_name": "workspaceOpened", "room": SESSION}))
    if event.session is None:
        raise CapabilityGapError("the startup reader only sees session_id")
    assert event.session == SESSION


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 11: reopen the exact opaque overseer session")
def test_resume(sample: Agent, tmp_path: Path) -> None:
    launch = _overseer._launch(settings(sample), sample, (), (), SESSION, True, tmp_path, repo=tmp_path, guardian="sample")
    if launch.arguments[:2] == ["resume", SESSION]:
        raise CapabilityGapError("fixture falls through to Codex resume syntax")
    assert launch.arguments[:2] == ["reopen", SESSION]


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 12: read a nested marketplace listing through the skill")
def test_discovery(sample: Agent, packaged_fixture: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry = _catalog.catalog_tool(_catalog.load_catalog(packaged_fixture, "release"), sample.tool)
    installed_folder = Path(sample.config_dir) / "extensions/legion"
    installed_folder.mkdir(parents=True)
    (installed_folder / "plugin.json").write_text('{"name":"legion","version":"1.2.3"}', encoding="utf-8")

    def listing(program: str, args: list[str], **_options: object) -> RunResult:
        assert Path(program).name == EXECUTABLE
        if args == entry.plugin.list_command:
            payload = {"extensions": [{"name": "legion@ps-legion-marketplace", "active": True, "version": "1.2.3"}]}
        else:
            assert args == entry.plugin.marketplace_list
            payload = {"marketplaces": [{"name": "ps-legion-marketplace", "source": str(packaged_fixture)}]}
        return RunResult(exit_code=0, output=json.dumps({"workspace": payload}), error="", timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", listing)
    try:
        installed = _plugins.registered_copy(entry, Path(sample.config_dir))
    except _plugins.PluginError as error:
        if str(error) != "fixture plugin listing returned invalid JSON":
            raise
        raise CapabilityGapError(str(error)) from error
    assert installed == ("1.2.3", installed_folder)


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 13: generate a native startup hook for the sample event")
def test_startup(packaged_fixture: Path) -> None:
    hooks = packaged_fixture / "plugins/legion/hooks/hooks.json"
    if "workspaceOpened" not in hooks.read_text(encoding="utf-8"):
        raise CapabilityGapError("generation did not register the sample startup event")


@pytest.mark.xfail(strict=True, raises=CapabilityGapError, reason="PR 14: publish the CLI onboarding guide")
def test_guide() -> None:
    path = REPO / "docs/adding-a-cli.md"
    if not path.is_file():
        raise CapabilityGapError("CLI onboarding guide is absent")
    assert path.read_text(encoding="utf-8").startswith("# Adding a CLI\n")
