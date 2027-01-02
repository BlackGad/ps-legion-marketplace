import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from pathlib import Path
from subprocess import CompletedProcess
from types import ModuleType, SimpleNamespace
from typing import IO, Literal
from unittest.mock import Mock

import psutil
import pytest
import test_repository
import test_tools_index
from app_fakes import make_link
from cli_runner import run, terminal
from click.testing import CliRunner
from conftest import REPO
from dispatch_fakes import reserve
from fake_cli import sample_listing, write_shim
from foundry_fakes import add_foundry, foundry
from launch_fakes import (
    authorize,
    fixture_caller,
    register_launch,
    seed_guardian,
)
from legion.cli import main
from legion.cli._finished_letters_option import FinishedLettersOption
from legion.cli._options_page import OptionsPage
from legion.cli._page_builders import _open_status
from legion.reports._status import StatusReport
from legion.reports._limits_view import browser_limits, limits_view
from legion.console import Renderer
from legion.core import (
    _lifetime,
    _plugin,
    _settings_io,
    _validate,
)
from legion.core._apply import Plan
from legion.core._exchange_archive import EXCHANGE_PROTOCOL
from legion.core._home import (
    REQUIRED_FILES,
    run_folder,
    settings_path,
)
from legion.core._launch_record import LAUNCH_ID, read_guardian_launch
from legion.core._run import RunResult, native_command
from legion.core._runtime_grants import ContainerEnvironmentError, canonical_grants, encode_runtime_grants
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ToolDescriptor,
    resolve_worker,
)
from legion.core._skill_limits import load_limits
from legion.hook._hook import mode_text
from legion.hook._turn_end import turn_end
from legion.host._post_client import PostClient
from legion.services.accounts import _accounts, _launch, _launchers
from legion.services.accounts._account_command import AccountCommand, account_command
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._remove import remove
from legion.services.context._context import context_call, read_prompt
from legion.services.context._pack import build_base_pack, build_member_pack
from legion.services.dispatch import (
    DispatchError,
    Request,
    _admit,
    _contained,
    _exchange,
    _journal,
    _local_run,
    _tool_version,
    start,
    wait,
)
from legion.services.dispatch._admit import fingerprint
from legion.services.dispatch._contained_run import guest_probe_words
from legion.services.dispatch._local_run import LocalRun
from legion.services.dispatch._runner import collect_result
from legion.services.dispatch._security import SecurityError, container_folder
from legion.services.foundry import _discovery
from legion.services.foundry._az import AzAccessToken
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.installation import _tool_install, _update, _user_path
from legion.services.launch import _start
from legion.services.lifecycle import _account_add, _catalog, _plugins
from legion.services.limits import AccountLimits, check_account
from legion.services.limits._pool import enroll_identity, remember as remember_pool
from legion.services.limits._summary import limit_summary
from legion.services.limits.limit_probes import (
    LimitRow,
    Measurement,
    ProbeError,
    _shared,
    probe,
)
from legion.services.repository import _repository
from legion.services.runs._entry import run_layout, supervise
from legion.services.runs._named_run import MemberCommand, NamedRun
from legion.services.sessions import _wake
from legion.services.sessions._session_store import SessionStore
from legion.services.lifecycle import _targets
from legion.services.lifecycle import _saved_path
from legion.services.lifecycle._knowledge import KnowledgePlanner
from legion.services.status._accounts import account_status
from legion.services.status._checks import Checks
from legion.services.status._models import (
    AccountStatus,
    KnowledgeStatus,
    LegionStatus,
    ServiceStatus,
    StatusReport as StatusData,
)
from legion.services.stores import Stores
from legion.services.workers import _container, _remote
from ssh_fake import seed_worker_identity
from strategy_fixtures import write_orchestrated_scaffold
from test_channel_pages import (
    DOWN,
    ENTER,
    ESC,
    Screen,
    drive,
)
from vt_screen import shown
from waiting import eventually

generator = test_tools_index.generator
code_repo_template = test_repository.code_repo_template
rules_repo = test_repository.repo

PLUGIN = REPO / "plugins/legion"
FIXTURES = REPO / "tests/fixtures/tools"
TOKEN = "a" * 32
FOURTH = "fixture"
EXECUTABLE = "sample-cli"
PLACEMENT_ACCOUNT_ID = "legion-fixture-placement-account"
FORMATS = json.loads((FIXTURES / "legion-fixture/formats.json").read_bytes())


def write_settings(home: Path, agent: Agent) -> None:
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [agent]})
    path.write_text(settings.model_dump_json(by_alias=True, exclude_none=True), encoding="utf-8")


@pytest.fixture
def client_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    commands = ("codex", EXECUTABLE)
    for name in commands:
        (bin_dir / name).touch()
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(shutil, "which", lambda name, **_options: str(bin_dir / name) if name in commands else None)


@pytest.fixture(scope="module")
def packaged_template(tmp_path_factory: pytest.TempPathFactory, generator: ModuleType) -> Path:
    root = tmp_path_factory.mktemp("sample-plugin")
    plugin = root / "plugins/legion"
    shutil.copytree(PLUGIN, plugin, ignore=shutil.ignore_patterns("__pycache__", ".venv", "dist", "src"))
    for name in ("install.sh", "install.ps1"):
        shutil.copyfile(REPO / name, root / name)
    (root / "tools").mkdir()
    skill = plugin / "skills/legion-fixture"
    shutil.copytree(FIXTURES / skill.name, skill)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(generator, "PLUGIN_ROOT", plugin)
        result = CliRunner().invoke(generator.main)
    assert result.exit_code == 0, result.output
    return root


@pytest.fixture
def packaged_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, generator: ModuleType, packaged_template: Path) -> Path:
    root = tmp_path / "source"
    shutil.copytree(packaged_template, root)
    monkeypatch.setattr(generator, "PLUGIN_ROOT", root / "plugins/legion")
    return root


def tree(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in root.rglob("*") if path.is_file() and not {"__pycache__", ".venv", "dist"}.intersection(path.relative_to(root).parts)}


def test_fixture_generation_round_trip(packaged_fixture: Path, generator: ModuleType) -> None:
    plugin = packaged_fixture / "plugins/legion"
    shutil.copytree(PLUGIN / "src", plugin / "src", ignore=shutil.ignore_patterns("__pycache__"))
    generated = tree(plugin)
    baseline = tree(PLUGIN)
    changed = {name for name in generated.keys() | baseline.keys() if generated.get(name) != baseline.get(name)}
    assert {"tools.json", "hooks/sample-hooks.json"} <= changed
    assert all(name.startswith("skills/legion-fixture/") or name in {"tools.json", "hooks/sample-hooks.json"} or (name.startswith("schemas/") and name.endswith(".schema.json")) for name in changed)
    expected = [tool.id for tool in _validate.load_descriptors() if tool.plugin]
    assert [entry.id for entry in _catalog.load_catalog(packaged_fixture, "release").tools] == sorted([*expected, FOURTH])
    runner = CliRunner()
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert tree(plugin) == generated
    skill = (plugin / "skills/legion-fixture").resolve()
    assert skill.is_relative_to(packaged_fixture.resolve())
    shutil.rmtree(skill)
    stale = runner.invoke(generator.main, ["--check"])
    assert stale.exit_code == 1
    assert (plugin / "hooks/sample-hooks.json").is_file()
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    assert tree(plugin) == baseline


def test_guide() -> None:
    guide = REPO / "docs/design/tools.md"
    assert guide.is_file(), "Publish the tools spec"
    contents = guide.read_text(encoding="utf-8")
    assert contents.startswith("# Tools, roles and accounts\n")
    assert "## Add a tool\n" in contents
    for name in ("DESIGN.md", "docs/reference.md", "AI.md"):
        page = REPO / name
        links = re.findall(r"\]\(([^)]+)\)", page.read_text(encoding="utf-8"))
        assert any((page.parent / target).resolve() == guide for target in links), f"Missing guide link in {name}"

    schema = json.loads((PLUGIN / "schemas/tool.schema.json").read_bytes())
    field_rows = re.findall(r"^\| ((?:`[\w.]+`(?:, )?)+) \|", contents, re.MULTILINE)
    fields = {field for row in field_rows for field in re.findall(r"`([\w.]+)`", row)}
    assert set(schema["required"]) <= fields

    def has_field(node: dict, parts: list[str]) -> bool:
        if not parts:
            return True
        if "$ref" in node:
            return has_field(schema["$defs"][node["$ref"].split("/")[-1]], parts)
        for keyword in ("anyOf", "oneOf"):
            if keyword in node:
                return any(has_field(branch, parts) for branch in node[keyword])
        field, *rest = parts
        if field in node.get("propertyNames", {}).get("enum", []):
            return has_field(node["additionalProperties"], rest)
        return field in node.get("properties", {}) and has_field(node["properties"][field], rest)

    for field in sorted(fields):
        assert has_field(schema, field.split(".")), f"Unknown descriptor field in the guide: {field}"


@pytest.mark.parametrize(
    ("sample_text", "agents_text", "expected"),
    [
        ("!include AGENTS.md\n", "Owner rules", "AGENTS.md"),
        ("Owner rules", "@STUDIO.md\n", "STUDIO.md"),
        ("!include AGENTS.md\n", "@STUDIO.md\n", None),
        ("See !include AGENTS.md for details.\n", "Owner rules", "AGENTS.md"),
        ("- !include AGENTS.md\n", "Owner rules", "AGENTS.md"),
        ("!include AGENTS.md.bak\n", "Owner rules", None),
        ("```\n!include AGENTS.md\n```", "Owner rules", None),
        ("@AGENTS.md\n", "Owner rules", None),
    ],
)
@pytest.mark.usefixtures("sample")
def test_rules_choice_from_descriptors(rules_repo: Path, sample_text: str, agents_text: str, expected: str | None) -> None:
    repo = rules_repo
    (repo / "STUDIO.md").write_text(sample_text, encoding="utf-8")
    (repo / "AGENTS.md").write_text(agents_text, encoding="utf-8")
    test_repository.git(repo, "add", ".")
    test_repository.git(repo, "commit", "--quiet", "-m", "Rules choice")
    requested = None
    if expected is None:
        with pytest.raises(_repository.RepositoryError, match=r"choose --rules-file: AGENTS\.md, STUDIO\.md"):
            _repository.setup(repo, "shared", None, None)
        assert not (repo / ".legion").exists()
        requested = expected = "STUDIO.md"
    _repository.setup(repo, "shared", None, requested)
    assert f"- Rules file: `{expected}`" in (repo / ".legion/configuration/workflow.md").read_text(encoding="utf-8")
    assert "## legion orchestration" in (repo / expected).read_text(encoding="utf-8")


@pytest.mark.usefixtures("sample")
def test_rules_choice_reads_changed_filename_and_prefix(packaged_fixture: Path, rules_repo: Path) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "hooks.rulesFile", "WORKBENCH.md")
    test_tools_index.edit_json(descriptor, "hooks.importPrefix", "include: ")
    (rules_repo / "WORKBENCH.md").write_text("include: AGENTS.md\n", encoding="utf-8")
    (rules_repo / "STUDIO.md").write_text("Old rules\n", encoding="utf-8")
    _repository.setup(rules_repo, "shared", None, None)
    assert "## legion orchestration" in (rules_repo / "AGENTS.md").read_text(encoding="utf-8")


@pytest.fixture
def sample(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    skills = packaged_fixture / "plugins/legion/skills"
    installed = PLUGIN / "skills"
    assert (skills / "legion-fixture/tool.json").is_file()
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", skills.parent)
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", skills.parent)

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
def test_fixture_prepares_local_member(sample: Agent, tmp_path: Path, packaged_fixture: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    layout = run_layout(tmp_path / "local", TOKEN)
    request = {"call": "start", "run": str(layout.directory), "model": "sample-model", "resume": None, "options": {}}
    monkeypatch.setattr(sys, "stdin", StringIO(json.dumps(request)))
    output = StringIO()
    with redirect_stdout(output):
        runpy.run_path(str(packaged_fixture / "plugins/legion/skills/legion-fixture/member.py"), run_name="__main__")
    plan = json.loads(output.getvalue())
    command = account_command(sample, tmp_path)
    assert command.words(plan["args"]) == [str(tmp_path / "bin" / EXECUTABLE), "work", "--brief", str(layout.brief)]
    assert command.environment({})["SAMPLE_HOME"] == sample.config_dir
    assert plan["stdin"] == "none"
    assert plan["fallback"] == "stdout"


class ReachedProbeError(Exception):
    # Stop at the probe process boundary.
    pass


def test_catalog(sample: Agent, tmp_path: Path) -> None:
    for render in (lambda: build_member_pack(sample.tool), lambda: build_base_pack(GuardianStore(tmp_path), "sample", tool=sample.tool).text):
        assert "`legion-fixture`" in render()


def test_catalog_renders_the_packaged_tool_in_limits(sample: Agent, monkeypatch: pytest.MonkeyPatch) -> None:
    report = AccountLimits(account="fixture-sample", tool=sample.tool, running=0, state="current", rows=[LimitRow(window="meter", used="30%")])
    output = StringIO()
    Renderer().write(limits_view([report]), output)
    lines = output.getvalue().splitlines()
    assert [cell.strip() for cell in lines[3].split("│")[1:-1]] == ["S Sample Studio", "▰▰▰▰▰▰▰▱▱▱  70%", "–", "–", "–"]
    assert "not started" in lines[4]
    monkeypatch.delenv("NO_COLOR", raising=False)
    output = StringIO()
    Renderer(color=True).write(limits_view([report]), output, screen=True)
    assert "\x1b[38;2;100;184;120mS Sample Studio" in output.getvalue()


@pytest.mark.parametrize("icon", [None, "../icon.svg", "missing.svg", "broken.svg"])
def test_catalog_uses_the_tool_initial_when_the_image_is_unavailable(sample: Agent, packaged_fixture: Path, icon: str | None) -> None:
    folder = packaged_fixture / "plugins/legion/skills/legion-fixture"
    manifest = folder / "tool.json"
    data = json.loads(manifest.read_text("utf-8"))
    if icon is not None:
        data["icon"] = icon
        manifest.write_text(json.dumps(data), "utf-8")
    (folder / "broken.svg").write_text("<not-svg/>", "utf-8")
    report = AccountLimits(account=sample.id, tool=sample.tool, running=0, state="unknown", rows=[])
    (subscription,) = browser_limits([report], datetime.now(UTC), grouped=True)
    assert (subscription.heading, subscription.icon, subscription.color) == ("Sample Studio", None, "#64B878")


def test_packaged_skills_discover_tools_without_the_install_catalog(sample: Agent, packaged_fixture: Path) -> None:
    (packaged_fixture / "plugins/legion/tools.json").unlink()
    assert get_tool(sample.tool).id == sample.tool
    assert "`legion-fixture`" in build_member_pack(sample.tool)


def test_catalog_refuses_a_linked_skill_folder(sample: Agent, packaged_fixture: Path, tmp_path: Path) -> None:
    skill = packaged_fixture / "plugins/legion/skills/legion-fixture"
    target = skill.rename(tmp_path / "outside-skill")
    make_link(skill, target)
    try:
        with pytest.raises(ValueError, match="update Legion and restart"):
            build_member_pack(sample.tool)
    finally:
        if sys.platform == "win32":
            skill.rmdir()
        else:
            skill.unlink()


@pytest.mark.usefixtures("client_environment")
def test_install_targets_and_reader_require_a_tool_descriptor(sample: Agent, packaged_fixture: Path, tmp_path: Path) -> None:
    plugin = packaged_fixture / "plugins/legion"
    descriptor = plugin / "skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "plugin.defaultConfigDir", "~/.sample")
    assert sample.tool in {tool.id for tool in _tool_install.load_tools() if _targets.outlander(tmp_path, tool) is not None}
    descriptor.unlink()
    assert sample.tool not in {tool.id for tool in _tool_install.load_tools() if _targets.outlander(tmp_path, tool) is not None}
    descriptor.with_name("limits.py").write_text("raise AssertionError('reader without a descriptor executed')", encoding="utf-8")
    with pytest.raises(ValueError, match=r"fixture.*run legion update"):
        load_limits(sample.tool)


@pytest.mark.usefixtures("client_environment")
def test_eligibility(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def read_banner(program: str, words: list[str], *_args: object, **_options: object) -> RunResult:
        assert Path(program) == tmp_path / "bin" / EXECUTABLE
        assert words == ["--version"]
        return RunResult(exit_code=0, output="Sample Studio 1.2.3\n", error="", timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", read_banner)
    assert _tool_version.host_tool_version(sample.tool) == "1.2.3"


@pytest.mark.parametrize(
    ("leaf", "value"),
    [
        ("command", "../sample-cli"),
        ("install.check", [r"C:\sample-cli", "--version"]),
        ("versionBanner", "Sample Studio"),
        ("versionBanner", "(?P<version>Sample Studio) {version}"),
    ],
)
def test_descriptor_refuses_invalid_executables_and_banners(sample: Agent, packaged_fixture: Path, leaf: str, value: object) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, leaf, value)
    with pytest.raises(ValueError, match=leaf.replace(".", r"\.")):
        _validate.load_tool_descriptor(sample.tool)


@pytest.mark.parametrize("proven", [False, True])
def test_container_admission_reads_packaged_placement(sample: Agent, packaged_fixture: Path, tmp_path: Path, proven: bool) -> None:
    if proven:
        descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
        test_tools_index.edit_json(descriptor, "member.capabilities", ["container"])
    # The definition is deliberately missing so no Docker command can run.
    error = "devcontainer" if proven else "does not run in a container"
    with pytest.raises(SecurityError, match=error):
        _contained.preflight(tmp_path / "missing", home=tmp_path, tool=sample.tool)


@pytest.mark.usefixtures("client_environment")
def test_account_add_refuses_ineligible_placements(sample: Agent, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for placement, reason in (("container", "does not run in a container"), ("build-box", "Sample Studio does not run on SSH workers")):
        assert _account_add.add_account(tmp_path, sample.tool, PLACEMENT_ACCOUNT_ID, placement, yes=False, source=None) == 1
        assert reason in capsys.readouterr().err
    assert not settings_path(tmp_path).exists()


@pytest.mark.usefixtures("client_environment", "sample")
def test_account_add_refuses_a_roster_tool_without_evidence_for_the_worker(packaged_fixture: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-claude/tool.json"
    test_tools_index.edit_json(descriptor, "member.capabilities", ["container", "ssh-windows"])
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    settings = {"schemaVersion": 1, "agents": [], "workers": [{"id": "build-box", "os": "linux", "identity": TOKEN}]}
    path.write_text(json.dumps(settings), encoding="utf-8")

    assert _account_add.add_account(tmp_path, "claude", PLACEMENT_ACCOUNT_ID, "build-box", yes=False, source=None) == 1
    assert "Claude Code does not support SSH workers running linux; its skill lists: windows." in capsys.readouterr().err
    assert json.loads(path.read_bytes()) == settings


@pytest.mark.parametrize(
    ("tool", "ssh_evidence", "reason"), [("fixture", ["linux"], "does not run on SSH workers"), ("claude", ["windows"], "does not support SSH workers"), ("claude", ["linux"], "")]
)
def test_settings_intersect_ssh_evidence_with_the_protocol_roster(sample: Agent, packaged_fixture: Path, tool: str, ssh_evidence: list[str], reason: str) -> None:
    descriptor = packaged_fixture / f"plugins/legion/skills/legion-{tool}/tool.json"
    test_tools_index.edit_json(descriptor, "member.capabilities", ["container", *(f"ssh-{system}" for system in ssh_evidence)])
    settings = {
        "schemaVersion": 1,
        "agents": [{"id": sample.id, "tool": tool, "worker": "build-box"}],
        "workers": [{"id": "build-box", "os": "linux", "identity": TOKEN}],
    }
    issues = [_validate.problem_line(problem) for problem in _validate.check_text(PersonalisationSettings, json.dumps(settings))[1]]
    assert (len(issues) == 1 and reason in issues[0]) if reason else issues == []


@pytest.mark.parametrize("tool", [FOURTH, "codex"])
@pytest.mark.usefixtures("client_environment")
def test_isolation(tool: str, sample: Agent, packaged_fixture: Path, tmp_path: Path) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.reserved", ["SAMPLE_RESERVED"])
    test_tools_index.edit_json(descriptor, "identityEnvironment.clearOnLaunch", ["SAMPLE_PARENT"])
    command = account_command(sample.model_copy(update={"tool": tool}), tmp_path)
    environment = command.environment({"SaMpLe_LoGiN_OLD": "decoy", "sample_reserved": "decoy", "sample_parent": "decoy", "KEEP": "yes"})
    assert environment["KEEP"] == "yes"
    assert not {"sample_reserved", "sample_parent"} & environment.keys()
    if tool == FOURTH:
        assert "SaMpLe_LoGiN_OLD" not in environment
        assert Path(environment["SAMPLE_LOGIN_DIR"]).is_dir()
        assert command.program.name == EXECUTABLE
    else:
        assert environment["SaMpLe_LoGiN_OLD"] == "decoy"


@pytest.mark.usefixtures("client_environment", "sample")
def test_worker_signin_uses_only_the_selected_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = tmp_path / ".legion/agents/sample-worker-account"
    profile.mkdir(parents=True)
    account = Agent.model_validate({"id": profile.name, "tool": "codex", "configDir": str(profile)})
    write_settings(tmp_path, account)
    identity = seed_worker_identity(tmp_path)
    monkeypatch.setattr(_lifetime, "administrator", lambda: False)
    monkeypatch.setenv("sAmPlE_lOgIn_OlD", "decoy")
    monkeypatch.setenv("cOdEx_ThReAd_Id", "decoy")
    monkeypatch.setenv("SAMPLE_KEEP", "yes")

    def sign_in(words: list[str], *, env: dict[str, str], **_options: object) -> CompletedProcess[str]:
        assert words[-2:] == ["login", "--device-auth"]
        assert env["CODEX_HOME"] == str(profile)
        assert env["SAMPLE_KEEP"] == "yes"
        assert "CODEX_THREAD_ID" not in {key.upper() for key in env}
        assert {key.upper(): value for key, value in env.items()}["SAMPLE_LOGIN_OLD"] == "decoy"
        return CompletedProcess(words, 0)

    monkeypatch.setattr(subprocess, "run", sign_in)
    assert _remote.main(["signin", str(EXCHANGE_PROTOCOL), identity, account.id], home=tmp_path) == 0


@pytest.mark.usefixtures("sample")
def test_runtime_grants_reserve_names_from_every_skill(packaged_fixture: Path) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.reserved", ["SAMPLE_RESERVED"])
    test_tools_index.edit_json(descriptor, "identityEnvironment.grantPrefixes", ["SAMPLE_CONTROL_"])
    for name in ("Sample_Reserved", "Sample_Login_Dir", "Sample_Home", "Disable_Telemetry", "Sample_Control_Old", "Claude_Code_Fixture"):
        with pytest.raises(ContainerEnvironmentError, match="reserved for launch controls"):
            canonical_grants([name], [], source_kind="dockerfile")
        with pytest.raises(ContainerEnvironmentError, match="reserved for launch controls"):
            encode_runtime_grants({name: "fixture"})
    grants: dict[str, str] = dict.fromkeys(("SAMPLE_LOGIN_OLD", "SAMPLE_PROBE_OLD", "GH_TOKEN", "GITHUB_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"), "fixture")
    assert json.loads(encode_runtime_grants(grants)) == grants


@pytest.mark.parametrize("relative", ["profiles", "profiles/fixture", "profiles/fixture/child", "unrelated"])
@pytest.mark.usefixtures("sample")
def test_container_mount_checks_every_skills_protected_directory(packaged_fixture: Path, tmp_path: Path, relative: str) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "plugin.defaultConfigDir", "~/profiles/fixture")
    folder = tmp_path / relative
    account = Agent.model_validate({"id": "fixture-account", "tool": "codex", "worker": "container", "configDir": str(folder)})
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [account]})
    if relative == "unrelated":
        assert container_folder(tmp_path, account, settings) == folder
    else:
        with pytest.raises(SecurityError, match="overlaps a host tool or credential folder"):
            container_folder(tmp_path, account, settings)


@pytest.mark.usefixtures("client_environment", "sample")
def test_version_probe_uses_the_skills_defaults(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.probeDefaults", {"SAMPLE_UPDATE": "off"})
    monkeypatch.setenv("sAmPlE_lOgIn_OlD", "decoy")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    def run(_program: str, _arguments: list[str], _timeout: int, env: dict[str, str], cwd: Path, **_options: object) -> RunResult:
        assert env["SAMPLE_UPDATE"] == "off"
        assert "SAMPLE_LOGIN_OLD" not in {key.upper() for key in env}
        assert Path(env["SAMPLE_HOME"]) == Path(env["SAMPLE_LOGIN_DIR"]) == Path(env["HOME"]) == cwd
        assert not list(cwd.iterdir())
        return RunResult(exit_code=0, output="Sample Studio 1.2.3", error="", timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", run)
    assert _tool_version.host_tool_version(FOURTH) == "1.2.3"


@pytest.mark.usefixtures("client_environment")
def test_limit_probe_uses_the_skills_defaults(sample: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-codex/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.probeDefaults", {"SAMPLE_UPDATE": "off"})
    monkeypatch.setenv("oPeNaI_aPi_KeY", "decoy")
    home = {name: str(tmp_path / name) for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME")}
    for name, value in home.items():
        monkeypatch.setenv(name, value)
    account = sample.model_copy(update={"tool": "codex"})

    def capture(_words: list[str], **options: object) -> None:
        env = options["env"]
        assert isinstance(env, dict)
        assert env["SAMPLE_UPDATE"] == "off"
        assert "OPENAI_API_KEY" not in {key.upper() for key in env}
        assert env["CODEX_HOME"] == account.config_dir
        assert {name: env[name] for name in home} == home
        raise ReachedProbeError

    monkeypatch.setattr(subprocess, "Popen", capture)
    with pytest.raises(ReachedProbeError):
        probe(account.tool, account_command(account, tmp_path), tmp_path, time.monotonic() + 20)


@pytest.mark.usefixtures("sample")
def test_quota_probe_isolates_login_environment_across_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    owner_config = tmp_path / "owner-gh"
    cwd = tmp_path / "probe"
    cwd.mkdir()
    monkeypatch.setenv("GH_CONFIG_DIR", str(owner_config))
    ambient = ("Gh_ToKeN", "gItHuB_tOkEn", "CoPiLoT_AMBIENT", "cLaUdE_cOdE_uSe_BeDrOcK", "oPeNaI_AMBIENT", "sAmPlE_lOgIn_OlD")
    for name in ambient:
        monkeypatch.setenv(name, "fixture")
    command = AccountCommand(tmp_path / "unused", [], {"CLAUDE_CONFIG_DIR": str(tmp_path / "profile")}, get_tool("claude"))

    def capture(_words: list[str], **options: object) -> None:
        env = options["env"]
        assert isinstance(env, dict)
        keys = {name.upper() for name in env}
        assert not keys.intersection(name.upper() for name in ambient)
        assert env["GH_CONFIG_DIR"] == str(cwd)
        assert env["GH_PROMPT_DISABLED"] == "1"
        raise ReachedProbeError

    monkeypatch.setattr(subprocess, "Popen", capture)
    with pytest.raises(ReachedProbeError):
        probe("claude", command, cwd, time.monotonic() + 20)


def test_guest_probe_uses_the_skills_guest_defaults(sample: Agent, packaged_fixture: Path) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-codex/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.guestDefaults", {"SAMPLE_GUEST": "isolated"})
    words = guest_probe_words(sample.model_copy(update={"tool": "codex"}), TOKEN, time.monotonic() + 20)
    assert words.count("SAMPLE_GUEST=isolated") == 1


def test_profile(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / ".legion/agents/legion-fixture-profile-account"
    account = sample.model_copy(update={"id": folder.name, "config_dir": str(folder), "worker": "container"})
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    assert _container.prepare_container_profile(tmp_path, account) == folder
    ini = folder / "profile.ini"
    expected = b"[workspace]\nlogin_store=file\n"
    assert ini.read_bytes() == expected
    written = ini.stat().st_mtime_ns
    _container.prepare_container_profile(tmp_path, account)
    assert (ini.read_bytes(), ini.stat().st_mtime_ns) == (expected, written)


def test_refuses_unknown_profile_scope(sample: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = packaged_fixture / "plugins/legion/skills/legion-fixture/account.py"
    script.write_text(script.read_text(encoding="utf-8").replace('PROFILE = ("worker"', 'PROFILE = ("workre"'), encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    with pytest.raises(_plugin.PackagedToolsError, match="out of date"):
        _container.prepare_container_profile(tmp_path, sample.model_copy(update={"worker": "container"}))


@pytest.mark.parametrize(("presence_only", "indicator", "accepted"), [(False, "ready", False), (True, "ready", True), (True, "link", False)])
def test_identity(sample: Agent, packaged_fixture: Path, tmp_path: Path, presence_only: bool, indicator: str, accepted: bool) -> None:
    sample = sample.model_copy(update={"id": PLACEMENT_ACCOUNT_ID})
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "identityEnvironment.localPresenceOnly", presence_only)
    test_tools_index.edit_json(descriptor, "loginFiles", {indicator: "connected"})
    Path(sample.config_dir).joinpath("connected").touch()
    deadlines: list[float] = []

    def quota(deadline: float) -> Measurement:
        deadlines.append(deadline)
        return Measurement(rows=[LimitRow(window="session", used="25%")], observed_at=1.0, blocks={})

    result = check_account(tmp_path, sample, guest_probe=quota)
    assert (result.state, result.reason, len(deadlines)) == (("current", None, 1) if accepted else ("unknown", "sign-in verification failed", 0))


@pytest.mark.parametrize("requires_terminal", [True, False])
def test_container_signin_uses_terminal_policy(
    sample: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], requires_terminal: bool
) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "member.capabilities", ["container"])
    test_tools_index.edit_json(descriptor, "identityEnvironment.requiresTerminal", requires_terminal)
    sample = sample.model_copy(update={"id": PLACEMENT_ACCOUNT_ID, "worker": "container", "config_dir": str(tmp_path / ".legion/agents" / PLACEMENT_ACCOUNT_ID)})
    write_settings(tmp_path, sample)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(sys, "stdin", StringIO())
    assert _container.container_signin(tmp_path, sample.id) == 1
    assert ("your own terminal" if requires_terminal else "account folder is missing") in capsys.readouterr().err


@pytest.mark.parametrize("login", ["match", "changed", "incomplete", "signed out", "timeout", "removed"])
def test_identity_pin_gates_quota(sample: Agent, tmp_path: Path, login: str) -> None:
    sample = sample.model_copy(update={"id": PLACEMENT_ACCOUNT_ID, "worker": "container", "config_dir": str(tmp_path / ".legion/agents" / PLACEMENT_ACCOUNT_ID)})
    write_settings(tmp_path, sample)
    worker = resolve_worker(PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [sample]}), sample.worker)
    assert enroll_identity(tmp_path, sample, worker, ("issuer", "subject"))
    if login == "removed":
        assert remove(tmp_path, sample.id)[0].startswith("Config folder kept")
        write_settings(tmp_path, sample)
    requests: list[tuple[str, float]] = []

    def identity(deadline: float) -> tuple[str, str] | None:
        requests.append(("identity", deadline))
        if login == "timeout":
            raise subprocess.TimeoutExpired(EXECUTABLE, 0)
        if login == "incomplete":
            return ("", "subject")
        return None if login == "signed out" else ("issuer", "alternate" if login == "changed" else "subject")

    def quota(deadline: float) -> Measurement:
        requests.append(("quota", deadline))
        return Measurement(rows=[LimitRow(window="session", used="25%")], observed_at=1.0, blocks={})

    result = check_account(tmp_path, sample, guest_probe=quota, guest_login=identity, worker=worker)
    if login == "match":
        assert result.state == "current"
        assert [name for name, _ in requests] == ["identity", "quota"]
        assert requests[1][1] >= requests[0][1]
    else:
        assert (result.state, result.reason) == ("unknown", "sign-in verification failed")
        assert [name for name, _ in requests] == ["identity"]


@pytest.mark.usefixtures("client_environment")
def test_limits(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command = account_command(sample, tmp_path)

    class Meter:
        def receive(self) -> dict[str, object]:
            return {"percent_used": 25}

    @contextmanager
    def open_meter(words: list[str], *_args: object, **_options: object) -> Iterator[Meter]:
        assert words == [str(tmp_path / "bin" / EXECUTABLE), "meter", "--json"]
        yield Meter()

    monkeypatch.setattr(_shared, "open_stdio", open_meter)
    reading = probe(sample.tool, command, tmp_path, time.monotonic() + 20.0)
    assert [(row.window, row.left) for row in reading.rows] == [("meter", "75%")]


@pytest.mark.usefixtures("client_environment")
@pytest.mark.parametrize(
    ("failure", "reason"),
    [(FileNotFoundError("private diagnostic"), "tool missing"), (subprocess.TimeoutExpired(EXECUTABLE, 0), "check timed out")],
)
def test_limit_probe_reports_why_it_could_not_run(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception, reason: str) -> None:
    def interrupted(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(subprocess, "Popen", interrupted)
    reading = check_account(tmp_path, sample)
    assert (reading.state, reading.reason) == ("unknown", reason)


@pytest.mark.usefixtures("client_environment")
def test_limit_probe_strips_skill_prefixes_for_every_account(sample: Agent, tmp_path: Path) -> None:
    inherited: dict[str, str] = dict.fromkeys(("sAmPlE_pRoBe_value", "claude_code_value", "openai_value", "unrelated"), "fixture")
    for agent in (sample, sample.model_copy(update={"tool": "codex"})):
        command = account_command(agent, tmp_path)
        assert set(command.environment(inherited, probe=tmp_path)) & inherited.keys() == {"unrelated"}
    assert account_command(sample, tmp_path).environment(inherited)["sAmPlE_pRoBe_value"] == "fixture"


def supervise_with_stderr(root: Path, home: Path, monkeypatch: pytest.MonkeyPatch, member: MemberCommand, stderr_bytes: bytes, *, code: int) -> None:
    (root / "repo").mkdir(parents=True)
    (root / "brief.md").touch()
    (root / "staged").write_text("1" * 40, encoding="ascii")
    (root / "launch.json").write_text(
        json.dumps({"args": [], "stdin": False, "mode": "review", "author": ["Fixture", "fixture@example.invalid"]}),
        encoding="utf-8",
    )

    class Finished:
        def poll(self) -> int:
            return code

    @contextmanager
    def own(*_args: object, stderr: IO[bytes], **_kwargs: object) -> Iterator[Finished]:
        stderr.write(stderr_bytes)
        yield Finished()

    monkeypatch.setattr(_lifetime, "own", own)
    monkeypatch.setattr(_lifetime, "end_and_confirm", lambda _process: True)
    NamedRun(root, within=home).supervise(lambda _launch: member)


@pytest.mark.parametrize("eligible", [True, False])
def test_selected_skill_reads_terminal_failure(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, eligible: bool) -> None:
    root = tmp_path / "run"
    member = MemberCommand(sample.tool, [EXECUTABLE], {}, eligible=eligible)
    supervise_with_stderr(root, tmp_path, monkeypatch, member, b"meter closed until 2099-01-02\n", code=0)
    manifest = json.loads((root / "result/result.json").read_bytes())
    assert manifest["hit"] == (datetime(2099, 1, 2, tzinfo=UTC).isoformat() if eligible else None)


def test_selected_skill_reads_model_failure_at_settlement(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stderr = tmp_path / "wt/.legion/temp/member.stderr"
    stderr.parent.mkdir(parents=True)
    assert reserve(
        tmp_path,
        account=sample.id,
        tool=sample.tool,
        model="requested-model",
        launch={"worker": "local", "run_token": TOKEN, "remote": "pending"},
        streams={str(stderr): "stderr.tail"},
    )
    process = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", process.pid, process.create_time())
    member = MemberCommand(sample.tool, [EXECUTABLE], {})
    root = run_folder(tmp_path) / "local" / TOKEN
    supervise_with_stderr(root, tmp_path, monkeypatch, member, b"studio rejected model: private-diagnostic\n", code=1)
    collect_result(SessionStore(tmp_path), "task-1", LocalRun(tmp_path, TOKEN), runner_pid=process.pid)
    waited = wait(tmp_path, "task-1", timeout=0)
    assert waited.code == 1
    assert f"model requested-model is not available for {sample.id}; pick another model" in waited.lines[0]


@pytest.mark.parametrize("preferred", ["studio", "workbench"])
@pytest.mark.usefixtures("client_environment", "sample")
def test_provider(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preferred: str) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    test_tools_index.edit_json(descriptor, "foundry.aliases", ["studio", "workbench"])
    test_tools_index.edit_json(descriptor, "foundry.preferredToken", preferred)
    deployments = [_discovery.DiscoveredDeployment(name=f"sample-{alias}-1", model=f"sample/{alias}") for alias in ("studio", "workbench")]
    monkeypatch.setattr(_discovery, "discover", lambda *_args: _discovery.FoundryDiscovery(source="management", error="", deployments=deployments))
    endpoint = "https://example-resource.cognitiveservices.azure.com"
    account = "fixture-provider-account"
    add_foundry(tmp_path, account, FOURTH, endpoint, [], None, None, True, False)
    [agent] = _settings_io.load(tmp_path).agents
    assert agent.provider is not None
    assert agent.provider.default == f"sample-{preferred}-1"
    command = account_command(agent, tmp_path, token_check=lambda: AzAccessToken.model_validate({"accessToken": "fixture"}))
    assert command.environment({})["SAMPLE_DEPLOYMENT"] == f"sample-{preferred}-1"


@pytest.mark.usefixtures("sample")
def test_foundry_descriptor_without_recipe_is_refused(packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan = packaged_fixture / "plugins/legion/skills/legion-fixture/account.py"
    plan.write_text("", encoding="utf-8")
    monkeypatch.setattr(_discovery, "discover", lambda *_args: pytest.fail("Azure discovery ran"))
    result = CliRunner().invoke(
        main, ["--home", str(tmp_path), "account", "add", FOURTH, "fixture-provider-account", "--provider", "foundry", "--endpoint", "https://example-resource.cognitiveservices.azure.com", "--list"]
    )
    assert result.exit_code == 1
    assert result.output.strip() == "Error: tool 'fixture' does not support Foundry"


@pytest.mark.parametrize(("arguments", "eligible"), [(["studio"], True), (["unknown-mode"], False), (["studio", "--batch"], False)])
@pytest.mark.usefixtures("client_environment")
def test_modes(sample: Agent, tmp_path: Path, arguments: list[str], eligible: bool) -> None:
    class ReachedChildError(Exception):
        pass

    launch_id = "a" * 32
    receipt = tmp_path / ".legion/run" / f"{launch_id}.launch"

    def before_start(environment: dict[str, str]) -> None:
        assert environment.get("LEGION_LAUNCH_ID") == (launch_id if eligible else None)
        assert receipt.is_file() == eligible
        raise ReachedChildError

    with pytest.raises(ReachedChildError):
        _launch.run_account_result(sample, arguments, tmp_path, environment={"LEGION_LAUNCH_ID": "inherited"}, launch_id=launch_id, before_start=before_start)


def test_conversation(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, packaged_fixture: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    (repo / ".legion/state").mkdir(parents=True)
    for name in ("configuration/project.json", "configuration/workflow.md", "scripts/index.md"):
        (repo / ".legion" / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / ".legion" / name).touch()
    launch = register_launch(tmp_path, sample.tool, sample.id, repo=repo, session=True)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    event = {"cwd": str(repo), "stop_hook_active": False, **FORMATS["event"]}
    hooks = json.loads((packaged_fixture / "plugins/legion/hooks/sample-hooks.json").read_bytes())
    assert hooks["hooks"][event["hook_event_name"]][0]["command"] == [
        "uv",
        "run",
        "--no-project",
        "--no-python-downloads",
        "--offline",
        "--python",
        ">=3.12",
        "${SAMPLE_EXTENSION_ROOT}/hooks/session_start.py",
        "--format",
        "text",
    ]
    environment = {"LEGION_HOME": str(tmp_path), "LEGION_LAUNCH_ID": launch}
    assert "start overseer" in mode_text(environment, event)

    monkeypatch.setattr(psutil.Process, "create_time", lambda _: time.time())
    assert reserve(tmp_path, "fixture-run", repo=repo)
    for invalid in ({"hook_event_name": "unrelated"}, {"stop_hook_active": None}):
        assert json.loads(turn_end(json.dumps(event | invalid), tmp_path, environment)) == {}
    assert json.loads(turn_end(json.dumps(event), tmp_path, environment)) == {"decision": "block", "reason": f"Wait on run fixture-run.\n{read_prompt([context_call(), context_call(repo)])}"}


@pytest.mark.integration
@pytest.mark.usefixtures("packaged_fixture")
def test_resume_uses_the_packaged_tool_plan(sample: Agent, tmp_path: Path, rules_repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path
    repo = rules_repo
    for name in REQUIRED_FILES:
        (repo / ".legion" / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / ".legion" / name).write_text('{"schemaVersion":1}' if name.endswith(".json") else "", encoding="utf-8")
    seed_guardian(home, "sample", "# Sample\n")
    write_settings(home, sample)
    session = FORMATS["event"]["room"]
    stored = SessionStore(home).create_session("sample", sample.tool, sample.id, repo)
    SessionStore(home).save_conversation_thread(stored.id, stored.conversations[0].id, session)
    SessionStore(home).create_session("sample", sample.tool, sample.id, repo)

    commands: list[list[str]] = []

    def account(agent: Agent, arguments: list[str], _home: Path, *, cwd: Path, **_options: object) -> int:
        assert agent.id == sample.id
        assert cwd == repo
        commands.append(arguments)
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    assert run(["--home", str(home), "--session", stored.id]) == 0
    assert commands == [["reopen", session, "studio", "start overseer"]]


@pytest.mark.parametrize("reason", ["opaque", "wrong-checkout", "unsettled"])
def test_member_resume_requires_a_settled_uuid_in_the_same_checkout(sample: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str) -> None:
    repo = tmp_path / "repo"
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    project = repo / _repository.PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    authorize(repo, monkeypatch)
    worktree = tmp_path / "wt"
    worktree.mkdir()
    write_settings(tmp_path, sample)
    prior_worktree = repo if reason == "wrong-checkout" else worktree
    launch = {"worker": "local", "fingerprint": fingerprint(tmp_path, sample), "remote": "pending"}
    assert _journal.reserve(
        tmp_path,
        "first",
        repo=str(repo),
        worktree=str(prior_worktree),
        worktree_key=os.path.normcase(str(prior_worktree.resolve())),
        brief=str(worktree / "first.md"),
        report=str(worktree / "first-report.md"),
        stdout="",
        log="",
        fallback="",
        temp=str(worktree),
        task="First",
        kind="build",
        intent="Record one session.",
        account=sample.id,
        tool=sample.tool,
        model=None,
        mode="build",
        caller="sample",
        launch_id="",
        expected_minutes=None,
        launch=launch,
    )
    process = psutil.Process()
    assert _journal.claim(tmp_path, "first", process.pid, process.create_time())
    session = FORMATS["event"]["room"] if reason == "opaque" else "13131313-1313-1313-1313-131313131313"
    collected = reason != "unsettled"
    assert _journal.finish(tmp_path, "first", process.pid, "done", exit_code=0, session_id=session, settlement_cleanup=collected, result_collected=collected)
    request = Request(
        id="second",
        repo=repo,
        worktree=worktree,
        account=sample.id,
        brief=worktree / "brief.md",
        report=worktree / "report.md",
        intent="Reopen the session.",
        resume="first",
        kind="build",
        task="Continue the work",
    )
    with pytest.raises(DispatchError, match="cannot resume first"):
        start(Stores(tmp_path), request, fixture_caller(tmp_path))
    assert _journal.get(tmp_path, "second") is None


@pytest.mark.parametrize(
    ("args", "reply"),
    [
        (["plugin", "marketplace", "list"], {"catalogs": [{"name": "fixture-source"}]}),
        (["plugin", "list"], {"addons": [{"name": "legion", "version": "2.3.4"}]}),
    ],
)
def test_fake_cli_lists_from_the_tools_formats(args: list[str], reply: dict[str, object], tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    script = Path(__file__).with_name("fake_cli.py")
    formats = tmp_path / "formats.json"
    formats.write_text(
        '{"listings": {"plugin marketplace list": {"catalogs": [{"name": "fixture-source"}]}, "plugin list": {"addons": [{"name": "legion", "version": "2.3.4"}]}}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("FAKE_CLI_LISTING_FORMATS", str(formats))
    monkeypatch.setattr(sys, "argv", [str(script), "quill", *args])

    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(script), run_name="__main__")

    assert result.value.code == 0
    assert json.loads(capsys.readouterr().out) == reply


@pytest.mark.parametrize("fault", ["", "malformed", "unknown", "wrong", "ambiguous", "ambiguous-copy", "linked"])
def test_discovery(sample: Agent, packaged_fixture: Path, monkeypatch: pytest.MonkeyPatch, fault: str) -> None:
    entry = _catalog.catalog_tool(_catalog.load_catalog(packaged_fixture, "release"), sample.tool)
    profile = Path(sample.config_dir)
    installed = profile / "extensions/versioned/legion"
    source = _plugins.Source.resolve(packaged_fixture, "release", True)
    shipped = packaged_fixture / "plugins/legion"
    (shipped / "metadata").mkdir()
    (shipped / "metadata/extension.json").write_text('{"name":"legion","version":"1.2.3"}', encoding="utf-8")
    monkeypatch.setenv("FAKE_CLI_MARKETPLACE_CHECKOUT", str(packaged_fixture))
    registered = bool(fault)

    def listing(program: str, args: list[str], **_options: object) -> RunResult:
        nonlocal registered
        assert Path(program).name == EXECUTABLE
        output = StringIO()
        if args == ["source", "add", packaged_fixture.as_posix()]:
            registered = True
        elif args == ["extension", "get", "legion"]:
            shutil.copytree(shipped, installed)
        elif args == ["extension", "drop", "legion"]:
            shutil.rmtree(installed)
        elif args == ["source", "drop", "ps-legion-marketplace"]:
            registered = False
        elif registered and (args[0] == "source" or fault == "linked" or installed.is_dir()):
            with redirect_stdout(output):
                assert sample_listing(args) == 0
            data = json.loads(output.getvalue())
            if args[0] == "source":
                (row,) = data["workspace"]["marketplaces"]
                invalid = {
                    "malformed": {},
                    "unknown": [{"name": row["name"]}],
                    "wrong": [{**row, "source": "sample/other"}],
                    "ambiguous": [row, row],
                }
                data["workspace"]["marketplaces"] = invalid.get(fault, [row])
            elif not fault:
                data["workspace"]["extensions"][0]["version"] = json.loads((installed / "metadata/extension.json").read_bytes())["version"]
            return RunResult(exit_code=0, output=json.dumps(data), error="", timed_out=False)
        else:
            key = "marketplaces" if args[0] == "source" else "extensions"
            output.write(json.dumps({"workspace": {key: []}}))
        return RunResult(exit_code=0, output=output.getvalue(), error="", timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", listing)
    if fault:
        if fault == "linked":
            physical = profile / "outside"
            shutil.copytree(shipped, physical / "versioned/legion")
            installed = profile / "extensions"
            make_link(installed, physical)
        else:
            shutil.copytree(shipped, installed)
        if fault == "ambiguous-copy":
            shutil.copytree(shipped, installed.with_name("duplicate"))
        with pytest.raises(_plugins.PluginError, match={"malformed": "invalid JSON", "ambiguous": "ambiguous", "ambiguous-copy": "ambiguous"}.get(fault, "origin|link")):
            _plugins.registered_copy(entry, profile, source=_plugins.Source("BlackGad/ps-legion-marketplace", "release"))
        return

    lines: list[str] = []
    assert _plugins.install(entry, profile, source, lines.append) == _plugins.InstallResult(_targets.PluginCopy("1.2.3", installed), "installed legion 1.2.3")
    before = tree(installed)
    lines.clear()
    assert _plugins.install(entry, profile, source, lines.append) == _plugins.InstallResult(_targets.PluginCopy("1.2.3", installed), "already done")
    (line,) = lines
    assert line.startswith("skip: legion 1.2.3")
    assert tree(installed) == before

    for manifest in (shipped / "metadata/extension.json", shipped / "plugin.json"):
        manifest.write_text('{"name":"legion","version":"1.2.4"}', encoding="utf-8")
    updated = _plugins.Source.resolve(packaged_fixture, "release", True)
    assert _plugins.install(entry, profile, updated, lines.append, updating=True) == _plugins.InstallResult(_targets.PluginCopy("1.2.4", installed), "1.2.3 -> 1.2.4")


def test_stale_skills_use_descriptor_root_and_manifest(sample: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_update, "PLUGIN_ROOT", packaged_fixture / "plugins/legion")
    root = tmp_path / "loaded"
    (root / "metadata").mkdir(parents=True)
    (root / "metadata/extension.json").write_text('{"name":"legion","version":"0.0.1"}', encoding="utf-8")
    assert _update.stale_skills(sample.tool, {"SAMPLE_EXTENSION_ROOT": str(root)}) == (
        "0.0.1",
        json.loads((packaged_fixture / "plugins/legion/plugin.json").read_bytes())["version"],
    )
    assert _update.stale_skills(sample.tool, {"PLUGIN_ROOT": str(root)}) is None


@pytest.fixture
def shared_signin_tool(packaged_fixture: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    plugin = packaged_fixture / "plugins/legion"
    skill = test_tools_index.write_page_tool(plugin, "Member only")
    descriptor = skill / "tool.json"
    test_tools_index.edit_json(descriptor, "sharedSignin", True)
    data = json.loads(descriptor.read_bytes())
    data["sharedSigninHint"] = "In the Quill window, type /logout. The app and editor extension share this sign-in."
    descriptor.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    return descriptor


@pytest.fixture
def menu_status(shared_signin_tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    def status(*_args: object, **_kwargs: object) -> StatusData:
        agents = _settings_io.load_or_empty(tmp_path).agents
        legion = LegionStatus(version=None, service=ServiceStatus(), post="unknown", knowledge=KnowledgeStatus(state="unknown"), folder=str(tmp_path))
        return StatusData(legion=legion, accounts=[AccountStatus(id=agent.id, tool=agent.tool) for agent in agents], workers=[], issues=[])

    monkeypatch.setattr("legion.services.status.status", status)
    monkeypatch.setattr(_tool_install, "load_tools", lambda: [get_tool("quill")])
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", shared_signin_tool.parents[2])
    return shared_signin_tool


@pytest.fixture
def menu_tool(menu_status: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    data = json.loads(menu_status.read_bytes())
    del data["configEnv"], data["plugin"]
    data.update(configArgument="--profile={folder}", signinArgs=["login"])
    menu_status.write_text(json.dumps(data), encoding="utf-8")
    bin_dir = tmp_path / "bin"
    write_shim(bin_dir, "quill", tmp_path / "unused.py")
    monkeypatch.setenv("PATH", str(bin_dir))
    return menu_status


@pytest.mark.parametrize("answer", ["y", "n", "keep", "another", "switch-yes", "switch-no"])
def test_status_add_account(menu_tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], answer: str) -> None:
    switching = answer.startswith("switch-")
    if switching:
        test_tools_index.edit_json(menu_tool, "signoutArgs", ["logout"])
    if switching or answer in ("keep", "another"):
        write_settings(tmp_path, Agent.model_validate({"id": "quill-home", "tool": "quill", "configDir": str(tmp_path / "profile")}))
    if switching:
        assert reserve(tmp_path, "shop-check", account="quill-home", tool="quill")
        SessionStore(tmp_path).create_session("river", "quill", "quill-home", tmp_path, open_chat=True)
    monkeypatch.delattr(load_limits("quill"), "read_pipe")
    launched = []

    def sign_in(agent: Agent, args: list[str], home: Path) -> _launch.LaunchResult:
        assert home == tmp_path
        launched.append((agent.id, args))
        return _launch.LaunchResult(0, None, None)

    monkeypatch.setattr(_launch, "run_account_result", sign_in)

    def press(screen: Screen) -> None:
        screen.see("+ Add an account")
        screen.step(DOWN + ENTER, "Choose a tool.")
        if switching or answer in ("keep", "another"):
            screen.see("Already added as quill-home")
            screen.step(ENTER, "Keep quill-home as it is")
            if answer == "keep":
                screen.step(DOWN + ENTER, "Choose a tool.")
                screen.step(ESC, "+ Add an account")
            elif answer == "another":
                screen.step(ENTER, "Sign out inside Quill first.")
                screen.step(ENTER, "+ Add an account")
            else:
                screen.step(ENTER, "+ Add an account")
        else:
            screen.see("Quill  Found on this computer")
            screen.step(ENTER, "Name of the account.")
            if answer == "y":
                screen.step("\x15My Account" + ENTER, "“My Account” cannot be a name.")
                screen.see("[F2] Use my-account")
                screen.step("\x1bOQ", "my-account")
            else:
                screen.step(ENTER, "+ Add an account")
        screen.press(ESC)

    def open_status() -> None:
        stdin = StringIO(answer.removeprefix("switch-") + "\n")
        monkeypatch.setattr(stdin, "isatty", lambda: switching)
        monkeypatch.setattr("click.termui.getchar", lambda **_: " ")
        monkeypatch.setattr(sys, "stdin", stdin)
        _open_status(tmp_path, StatusReport(Stores(tmp_path)), False)

    drive(monkeypatch, tmp_path, press, size=[48, 25], open_page=open_status)
    registered = {"y": ["my-account"], "n": [], "keep": ["quill-home"], "another": ["quill-home"]}
    assert [agent.id for agent in _settings_io.load_or_empty(tmp_path).agents] == (["quill-home"] if switching else registered[answer])
    expected_launches = {"y": [("my-account", ["login"])], "another": [("quill-home", ["login"])], "switch-yes": [("quill-home", ["logout"]), ("quill-home", ["login"])]}
    assert launched == expected_launches.get(answer, [])
    output = capsys.readouterr().out
    if answer in ("y", "n"):
        assert output.index("Add plan:") < output.index("Apply? [y/N]")
        assert ("Nothing changed." in output) == (answer == "n")
        assert "--yes" not in output
    if switching:
        assert output.count("Sign out now? [y/N]") == 1
        assert "quill-home is working on a task now: shop-check." in output
        assert "river is open on quill-home." in output
        assert ("Nothing changed. You are still signed in." in output) == (answer == "switch-no")


def _see_wrapped_menu_text(screen: Screen, message: str) -> None:
    eventually(lambda: message in " ".join(" ".join(shown(screen.output.getvalue(), 48, 25)).split()), message, timeout=10)


@pytest.mark.usefixtures("menu_tool")
def test_account_menu_rejects_taken_names_before_the_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    write_settings(tmp_path, Agent.model_validate({"id": "taken", "tool": "fixture", "configDir": str(tmp_path / "profile")}))
    kept = tmp_path / ".legion/agents/quill-home"
    kept.mkdir(parents=True)
    (kept / "kept.txt").touch()

    def press(screen: Screen) -> None:
        screen.see("+ Add an account")
        screen.step(DOWN + ENTER, "Choose a tool.")
        screen.step(ENTER, "quill1")
        screen.step("\x15taken" + ENTER, "'taken' already exists")
        screen.step("\x15legion" + ENTER, "reserved for an owner command")
        screen.press("\x15quill-home" + ENTER)
        _see_wrapped_menu_text(screen, "already has data")
        screen.step(ESC, "Choose a tool.")
        screen.step(ESC, "+ Add an account")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, press, size=[48, 25], open_page=lambda: _open_status(tmp_path, StatusReport(Stores(tmp_path)), False))
    assert "Add plan:" not in capsys.readouterr().out


@pytest.mark.parametrize("when", ["approval", "signin"])
def test_account_menu_interrupt_returns_to_status(menu_tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], when: str) -> None:
    test_tools_index.edit_json(menu_tool, "signinHint", ["Sign in inside the tool."])
    monkeypatch.setattr(_launch, "run_account_result", Mock(side_effect=AssertionError("No tool should open")))

    class InterruptedInput(StringIO):
        def isatty(self) -> bool:
            return True

        def readline(self, size: int = -1) -> str:
            if when == "approval" or self.tell():
                raise KeyboardInterrupt
            return super().readline(size)

    def open_status() -> None:
        monkeypatch.setattr(sys, "stdin", InterruptedInput("y\n"))
        monkeypatch.setattr("click.termui.getchar", lambda **_: " ")
        _open_status(tmp_path, StatusReport(Stores(tmp_path)), False)

    def press(screen: Screen) -> None:
        screen.see("+ Add an account")
        screen.step(DOWN + ENTER, "Choose a tool.")
        screen.step(ENTER, "Name of the account.")
        screen.step(ENTER, "+ Add an account")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, press, size=[48, 25], open_page=open_status)
    captured = capsys.readouterr()
    assert [agent.id for agent in _settings_io.load_or_empty(tmp_path).agents] == (["quill-home"] if when == "signin" else [])
    if when == "approval":
        assert "Nothing changed." in captured.out
    else:
        assert "Press Enter to open Quill." in captured.out
        assert "Cancelled." in captured.err


def test_account_menu_returns_to_the_same_choice(menu_status: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    test_tools_index.edit_json(menu_status, "member.capabilities", ["container"])
    write_settings(tmp_path, Agent.model_validate({"id": "quill-home", "tool": "quill", "configDir": str(tmp_path / "profile")}))

    def press(screen: Screen) -> None:
        screen.see("+ Add an account")
        screen.step(DOWN + ENTER, "Already added as quill-home")
        screen.step(ENTER, "You need to do nothing.")
        screen.see("Both work at the same time.")
        screen.press(DOWN * 2 + ENTER)
        _see_wrapped_menu_text(screen, "--container default")
        screen.step(ESC, "❯ Add a second account in a container")
        screen.step(ESC, "Already added as quill-home")
        screen.step(ESC, "+ Add an account")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, press, size=[48, 25], open_page=lambda: _open_status(tmp_path, StatusReport(Stores(tmp_path)), False))


def test_account_menu_signs_in_using_the_installer_path(menu_tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = {"kind": "script", "url": "https://fixture.test/install.ps1"}
    windows = {"wingetId": "Example.Quill", "portableCommand": "quill.exe", "download": {"msi": script, "zip": script}}
    test_tools_index.edit_json(menu_tool, "install.windows", windows)
    bin_dir = tmp_path / "installer-bin"
    write_shim(bin_dir, "winget", tmp_path / "unused.py")
    monkeypatch.setenv("PATH", str(bin_dir))
    installed = tmp_path / "installed"
    monkeypatch.setattr(_saved_path, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(_user_path, "persistent_folders", lambda: [str(installed)] if installed.is_dir() else [])
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "windows")
    monkeypatch.setattr(_tool_install, "run_command", Mock(return_value=RunResult(exit_code=0, output="Quill 1.2.3", error="", timed_out=False)))

    def install(_installer: _tool_install.ToolInstaller, command: list[str], *, interactive: bool = True) -> int:
        assert command == _tool_install.winget_command("Example.Quill")
        assert not interactive
        write_shim(installed, "quill", tmp_path / "unused.py")
        return 0

    def sign_in(agent: Agent, args: list[str], home: Path) -> _launch.LaunchResult:
        assert (agent.id, args, home) == ("quill-home", ["login"], tmp_path)
        command = _launchers.stock_command(get_tool("quill"))
        assert command is not None
        assert command.parent == installed
        return _launch.LaunchResult(0, None, "fixture")

    launch = Mock(side_effect=sign_in)
    monkeypatch.setattr(_tool_install.ToolInstaller, "execute", install)
    monkeypatch.setattr(_launch, "run_account_result", launch)

    def open_status() -> None:
        monkeypatch.setattr(sys, "stdin", StringIO("y\n"))
        _open_status(tmp_path, StatusReport(Stores(tmp_path)), False)

    def press(screen: Screen) -> None:
        screen.see("+ Add an account")
        screen.step(DOWN + ENTER, "Legion can install it")
        screen.step(ENTER, "Name of the account.")
        screen.step(ENTER, "+ Add an account")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, press, size=[48, 25], open_page=open_status)
    launch.assert_called_once()
    assert os.environ["PATH"] == str(bin_dir)


@pytest.mark.parametrize("template", ["--profile=default", "--profile={folder}/{folder}", "--profile={folder}"])
def test_config_argument_requires_one_folder_and_no_variable(shared_signin_tool: Path, template: str) -> None:
    data = json.loads(shared_signin_tool.read_bytes())
    data["configArgument"] = template
    with pytest.raises(ValueError, match="Choose either configEnv or configArgument" if template == "--profile={folder}" else "String should match pattern"):
        ToolDescriptor.model_validate(data)


@pytest.mark.parametrize(
    ("scenario", "platform"),
    [
        ("accept", "linux"),
        ("decline", "linux"),
        ("fail", "linux"),
        ("manual", "linux"),
        ("accept", "windows"),
        ("fail", "windows"),
        ("missing from PATH", "windows"),
        ("check fails", "windows"),
        ("manual", "windows"),
    ],
)
def test_account_add_offers_install_without_plugin(shared_signin_tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scenario: str, platform: str) -> None:
    data = json.loads(shared_signin_tool.read_bytes())
    del data["configEnv"], data["plugin"]
    data["configArgument"] = "--profile={folder}"
    recipe = ["quill-installer", "--install"]
    data["install"]["linux"]["commands"] = [] if scenario == "manual" else [recipe]
    bin_dir = tmp_path / "bin"
    if platform == "windows" and scenario != "manual":
        script = {"kind": "script", "url": "https://fixture.test/install.ps1"}
        data["install"]["windows"] = {"wingetId": "Example.Quill", "portableCommand": "quill.exe", "download": {"msi": script, "zip": script}}
        recipe = _tool_install.winget_command("Example.Quill")
        write_shim(bin_dir, "winget", tmp_path / "unused.py")
    shared_signin_tool.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(_tool_install, "current_platform", lambda: platform)
    monkeypatch.setenv("PATH", str(bin_dir))
    commands = []

    def install(_installer: _tool_install.ToolInstaller, command: list[str], *, interactive: bool = True) -> int:
        assert command == recipe
        assert interactive == (platform != "windows")
        commands.append(command)
        if scenario == "fail":
            return 1
        if scenario != "missing from PATH":
            write_shim(bin_dir, "quill", tmp_path / "unused.py")
        return 0

    check = Mock(return_value=RunResult(exit_code=int(scenario == "check fails"), output="Quill 1.2.3", error="", timed_out=False))
    monkeypatch.setattr(_tool_install.ToolInstaller, "execute", install)
    monkeypatch.setattr(_tool_install, "run_command", check)
    home = tmp_path / "alternate home"
    home.mkdir()
    folder = home / ".legion/agents/quill-a"
    args = ["--home", str(home), "account", "add", "quill", "quill-a"]
    result = CliRunner().invoke(main, args, input="n\n" if scenario == "decline" else "y\n")
    assert result.exit_code == int(scenario in {"fail", "missing from PATH", "check fails", "manual"}), result.output
    assert len(commands) == int(scenario in {"accept", "fail", "missing from PATH", "check fails"})
    assert check.call_count == int(scenario in {"accept", "check fails"})
    if check.called:
        profile, *arguments = check.call_args.args[1]
        assert profile.startswith("--profile=")
        assert arguments == ["--version"]
    assert folder.is_dir() == (scenario == "accept")
    assert [agent.id for agent in _settings_io.load_or_empty(home).agents] == (["quill-a"] if scenario == "accept" else [])
    if scenario == "manual":
        assert data["install"]["hint"] in result.output
        assert "Apply?" not in result.output
    else:
        assert result.output.index(f"Install quill ({' '.join(recipe)})") < result.output.index("Apply? [y/N]")
    if scenario == "decline":
        assert "Nothing changed. Run again with --yes to apply." in result.output
    if scenario == "fail":
        failure = f"legion --home '{home}' tool install --tool quill with the method above and --yes." if platform == "windows" else "quill installation command exited 1"
        assert failure in result.output
        assert "Retry:" in result.output
    if scenario == "missing from PATH":
        assert "quill is still missing from PATH. Open a new terminal, then run this command again." in result.output
        assert f"Retry: legion --home '{home}' account add quill quill-a" in result.output
    if scenario == "check fails":
        assert "Repair the installation, then run this command again." in result.output
    if scenario == "accept":
        rows = [line.split() for line in result.output.split("Results:\n", 1)[1].splitlines() if line.strip()]
        assert ["quill", *str(home).split(), "available"] in rows
        assert ["quill-a", *str(folder).split(), "created"] in rows
    assert ("account signin quill-a" in result.output) == (scenario == "accept")


@pytest.fixture
def argument_tool(shared_signin_tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Agent:
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", shared_signin_tool.parents[2])
    data = json.loads(shared_signin_tool.read_bytes())
    del data["configEnv"], data["plugin"]
    data.update(configArgument="--profile={folder}", signinArgs=["login"], versionBanner="Quill {version}")
    shared_signin_tool.write_text(json.dumps(data), encoding="utf-8")
    script = tmp_path / "fake_quill.py"
    script.write_text("import json, sys\nprint(json.dumps(sys.argv[2:]))\n", encoding="utf-8")
    bin_dir = tmp_path / "bin"
    write_shim(bin_dir, "quill", script)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    assert run(["--home", str(tmp_path), "account", "add", "quill", "quill-a", "--yes"]) == 0
    (agent,) = _settings_io.load(tmp_path).agents
    assert Path(agent.config_dir).is_dir()
    agent = agent.model_copy(update={"config_dir": str(tmp_path / "custom profile")})
    Path(agent.config_dir).mkdir()
    write_settings(tmp_path, agent)
    return agent


@pytest.mark.integration
def test_config_argument_signin_and_run(argument_tool: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    args = ["--home", str(tmp_path)]
    capsys.readouterr()
    assert run([*args, "account", "signin", argument_tool.id]) == 0
    output = capsys.readouterr().out
    assert json.dumps([f"--profile={argument_tool.config_dir}", "login"]) in output.splitlines()
    assert "All Quill programs on this computer use one sign-in." in output
    assert "Press Enter" not in output
    assert run([*args, "run", "--account", argument_tool.id, "--", "ask", "two words"]) == 0
    assert json.loads(capsys.readouterr().out) == [f"--profile={argument_tool.config_dir}", "ask", "two words"]
    test_tools_index.edit_json(_plugin.PLUGIN_ROOT / "skills/legion-quill/tool.json", "signoutArgs", ["logout"])
    stdin = StringIO("y\n")
    monkeypatch.setattr(stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stdin", stdin)
    assert run([*args, "account", "signin", argument_tool.id, "--switch"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert [json.loads(line) for line in lines if line.startswith("[")] == [
        [f"--profile={argument_tool.config_dir}", "logout"],
        [f"--profile={argument_tool.config_dir}", "login"],
    ]


@pytest.mark.parametrize("outcome", ["yes", "no", "eof", "piped", "missing", "worker", "failed", "stopped", "isolated"])
def test_switch_account(shared_signin_tool: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], outcome: str) -> None:
    descriptor = shared_signin_tool
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", descriptor.parents[2])
    if outcome != "missing":
        test_tools_index.edit_json(descriptor, "signoutArgs", ["logout"])
    if outcome == "isolated":
        test_tools_index.edit_json(descriptor, "sharedSignin", False)
    profile = tmp_path / "profile"
    profile.mkdir()
    account = Agent.model_validate({"id": "quill-a", "tool": "quill", "configDir": str(profile)})
    if outcome == "worker":
        test_tools_index.edit_json(descriptor, "member.capabilities", ["container"])
        account = account.model_copy(update={"worker": "container"})
    write_settings(tmp_path, account)
    assert reserve(tmp_path, "other-task", account="other-account", tool="quill", launch={"worker": "container"})
    sessions = SessionStore(tmp_path)
    sessions.create_session("other-guardian", "fixture", "other-account", tmp_path, open_chat=True)
    if outcome != "isolated":
        assert reserve(tmp_path, "shop-check", account=account.id, tool="quill")
        sessions.create_session("river", "quill", account.id, tmp_path, open_chat=True)
    if outcome == "yes":
        assert reserve(tmp_path, "older-task", account="previous-id", tool="quill", launch={"worker": "local"})
        sessions.create_session("older-guardian", "quill", "previous-id", tmp_path, open_chat=True)
        broken = sessions.create_session("broken", "quill", account.id, tmp_path, open_chat=True)
        (sessions.sessions_folder() / broken.id / "session.json").write_text("{", encoding="utf-8")
    capsys.readouterr()
    child_args: list[list[str]] = []

    def launch(agent: Agent, arguments: list[str], home: Path) -> _launch.LaunchResult:
        assert (agent, home) == (account, tmp_path)
        child_args.append(arguments)
        if arguments == ["logout"]:
            return _launch.LaunchResult(7 if outcome == "failed" else 0, None, "update" if outcome == "stopped" else None)
        return _launch.LaunchResult(0, None, None)

    monkeypatch.setattr(_launch, "run_account_result", launch)
    monkeypatch.delattr(load_limits("quill"), "read_pipe")
    answers = {"no": "n\n", "eof": ""}.get(outcome, "y\n")
    stdin = StringIO(answers)
    monkeypatch.setattr(stdin, "isatty", lambda: outcome != "piped")
    monkeypatch.setattr(sys, "stdin", stdin)
    code = run(["--home", str(tmp_path), "account", "signin", account.id, "--switch"])
    result = capsys.readouterr()
    output = result.out + result.err
    if outcome in {"no", "eof", "failed", "stopped"}:
        assert output.startswith(
            "This signs out every Quill program on this computer.\n"
            "quill-a is working on a task now: shop-check.\n"
            "If you sign out, this task can stop before it is finished.\n"
            "river is open on quill-a.\n"
            "Then you sign in again, with this or another account.\n\n"
            "Sign out now? [y/N]"
        )
    assert "other-task" not in output
    assert "other-guardian" not in output
    if outcome == "yes":
        assert "quill-a is working on tasks now: shop-check, older-task." in output
        assert "older-guardian is open on previous-id." in output
        assert "Legion could not check every open Guardian." in output
    if outcome == "isolated":
        assert output.startswith("This signs out quill-a.\nThen you sign in again, with this or another account.\n\nSign out now? [y/N]")
    if outcome in {"yes", "isolated"}:
        assert code == 0
        assert child_args == [["logout"], []]
        assert "Signing out...\nYou are signed out." in output
    elif outcome in {"failed", "stopped"}:
        assert code != 0
        assert child_args == [["logout"]]
        assert "account signin quill-a --switch" in output
        assert "You are signed out." not in output
    else:
        assert not child_args
        if outcome in {"missing", "worker"}:
            assert "Legion cannot sign out of Quill. Open it and change the account there:" in output
            assert "account signin quill-a\n" in output
        else:
            assert "account signin quill-a --switch" in output
            if outcome == "piped":
                assert "Sign out now?" not in output
            else:
                assert "Nothing changed. You are still signed in." in output


def test_signout_without_a_profile_requires_shared_signin(shared_signin_tool: Path) -> None:
    data = json.loads(shared_signin_tool.read_bytes())
    del data["configEnv"], data["plugin"]
    data["signoutArgs"] = ["logout"]
    assert ToolDescriptor.model_validate(data).shared_signin
    data["sharedSignin"] = False
    with pytest.raises(ValueError, match="signoutArgs needs a profile folder or sharedSignin"):
        ToolDescriptor.model_validate(data)


def test_provider_signin_has_no_check_or_switch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    account = Agent.model_validate(foundry("api-account", "codex", "example-model", [{"name": "example-model"}]))
    write_settings(tmp_path, account)
    calls: list[list[str]] = []

    def launch(agent: Agent, arguments: list[str], home: Path) -> _launch.LaunchResult:
        assert (agent, home) == (account, tmp_path)
        calls.append(arguments)
        return _launch.LaunchResult(0, None, None)

    monkeypatch.setattr(_launch, "run_account_result", launch)
    monkeypatch.setattr("legion.services.limits.check_account", lambda *_args, **_kwargs: pytest.fail("provider sign-in ran a check"))
    command = ["--home", str(tmp_path), "account", "signin", account.id]
    assert run(command) == 0
    assert calls == [[]]
    capsys.readouterr()
    assert run([*command, "--switch"]) == 1
    assert "Open Azure CLI and change the account there:" in capsys.readouterr().out
    assert calls == [[]]


@pytest.mark.parametrize("stopped", [False, True])
def test_switch_account_after_signout(argument_tool: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stopped: bool) -> None:
    descriptor = _plugin.PLUGIN_ROOT / "skills/legion-quill/tool.json"
    test_tools_index.edit_json(descriptor, "signoutArgs", ["logout"])
    test_tools_index.edit_json(descriptor, "signinHint", ["Sign in in the browser, if it opens."])
    worker = resolve_worker(_settings_io.load(tmp_path), None)
    calls: list[list[str]] = []
    seen_checks: list[bool] = []

    def read_pipe(_pipe: object) -> Measurement:
        seen_checks.append(bool(calls))
        if calls:
            raise ProbeError("not signed in")
        return Measurement([LimitRow(window="weekly", used="10%")], time.time(), {})

    def launch(agent: Agent, arguments: list[str], home: Path) -> _launch.LaunchResult:
        assert (agent, home) == (argument_tool, tmp_path)
        calls.append(arguments)
        output = capsys.readouterr().out
        if arguments == ["logout"]:
            assert "In the Quill window:" not in output
            return _launch.LaunchResult(0, None, None)
        assert output == "You are signed out.\n\nIn the Quill window:\n  1. Sign in in the browser, if it opens.\n\nPress Enter to open Quill.\n"
        return _launch.LaunchResult(0 if stopped else 130, None, _launch.UPDATE_STOP if stopped else None)

    monkeypatch.setattr(load_limits("quill"), "read_pipe", read_pipe)
    monkeypatch.setattr(_shared, "open_stdio", lambda *_args, **_kwargs: nullcontext(object()))
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    limit_summary(tmp_path, argument_tool, worker)
    remember_pool(tmp_path, argument_tool, worker, ["fixture-user"], plan=None)
    root = tmp_path / ".legion/temp/limits"
    [reading] = (root / "readings").iterdir()
    [pool] = (root / "pool").iterdir()

    stdin = StringIO("y\n\n")
    monkeypatch.setattr(stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(_launch, "run_account_result", launch)
    assert run(["--home", str(tmp_path), "account", "signin", argument_tool.id, "--switch"]) == (1 if stopped else 130)
    assert calls == [["logout"], ["login"]]
    assert not reading.exists()
    assert not pool.exists()
    result = capsys.readouterr()
    if stopped:
        assert seen_checks == [False]
        assert "Sign-in was interrupted after sign-out." in result.err
        assert f"account signin {argument_tool.id}\n" in result.err
    else:
        assert seen_checks == [False, True]
        assert "quill-a is not signed in yet, so Legion cannot use it.\nYour own Quill is signed out too." in result.out
        assert result.err == ""


@pytest.mark.parametrize(
    ("outcome", "interactive", "show_steps", "window_code"),
    [
        ("signed in", True, True, 1),
        ("signed in", False, True, 0),
        ("not signed in", True, True, 130),
        ("check offline", True, True, 1),
        ("local provider", True, False, 0),
        ("update stop", True, True, 0),
        ("interrupt", True, True, 0),
    ],
)
def test_local_signin_guidance_and_check(
    argument_tool: Agent,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    outcome: Literal["signed in", "not signed in", "check offline", "local provider", "update stop", "interrupt"],
    interactive: bool,
    show_steps: bool,
    window_code: int,
) -> None:
    capsys.readouterr()
    descriptor = _plugin.PLUGIN_ROOT / "skills/legion-quill/tool.json"
    if show_steps:
        test_tools_index.edit_json(descriptor, "signinHint", ["Sign in in the browser, if it opens.", "Type /quit to come back."])
    waits = interactive and show_steps
    events: list[str] = []

    class Input(StringIO):
        def isatty(self) -> bool:
            return interactive

        def readline(self, size: int = -1) -> str:
            events.append("enter")
            if outcome == "interrupt":
                raise KeyboardInterrupt
            return super().readline(size)

    def launch(agent: Agent, arguments: list[str], home: Path) -> _launch.LaunchResult:
        assert (agent, arguments, home) == (argument_tool, ["login"], tmp_path)
        expected = "All Quill programs on this computer use one sign-in.\nIf you sign in or out here, your own Quill changes too.\n"
        if show_steps:
            expected += "\nIn the Quill window:\n  1. Sign in in the browser, if it opens.\n  2. Type /quit to come back.\n\n"
        if waits:
            expected += "Press Enter to open Quill.\n"
        assert capsys.readouterr().out == expected
        events.append("window")
        return _launch.LaunchResult(window_code, None, _launch.UPDATE_STOP if outcome == "update stop" else None)

    def read_pipe(_pipe: object) -> Measurement:
        events.append("check")
        if outcome in ("not signed in", "check offline"):
            raise ProbeError(outcome)
        return Measurement([LimitRow(used="10%")], time.time(), {})

    @contextmanager
    def pipe(words: list[str], *_args: object, **_options: object) -> Iterator[object]:
        assert words[1] == f"--profile={argument_tool.config_dir}"
        yield object()

    reader = load_limits("quill")
    monkeypatch.setattr(reader, "read_pipe", read_pipe)
    monkeypatch.setattr(reader, "local_provider", lambda _folder: outcome == "local provider", raising=False)
    monkeypatch.setattr(sys, "stdin", Input("\n"))
    monkeypatch.setattr(_launch, "run_account_result", launch)
    monkeypatch.setattr(_shared, "open_stdio", pipe)
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    command = ["--home", str(tmp_path), "account", "signin", argument_tool.id]
    if outcome == "interrupt":
        remember_pool(tmp_path, argument_tool, resolve_worker(_settings_io.load(tmp_path), None), ["fixture-user"], plan=None)
        [pool] = (tmp_path / ".legion/temp/limits/pool").iterdir()
        assert run(command) == 1
        assert pool.is_file()
        assert events == ["enter"]
        assert "Aborted!" in capsys.readouterr().err
        return
    assert run(command) == window_code
    expected_events = (["enter"] if waits else []) + ["window"]
    result = capsys.readouterr()
    assert bool(result.err) == (outcome == "check offline")
    if outcome in ("local provider", "update stop"):
        assert events == expected_events
        assert result.out == ""
        return
    assert events == [*expected_events, "check"]
    output = result.out
    assert output.startswith("Checking the sign-in...\n")
    if outcome == "signed in":
        assert "quill-a is signed in. Legion can use it now." in output
    elif outcome == "not signed in":
        assert "quill-a is not signed in yet, so Legion cannot use it." in output
        assert f"Try again\n    legion --home '{tmp_path}' account signin quill-a" in output
        assert "Do it later\n    Your other accounts work as before." in output
    else:
        assert "Legion could not check the sign-in: no internet connection.\nIf you finished the steps, you can leave it like this." in output
        assert f"Check again later\n    legion --home '{tmp_path}' limits --id quill-a" in output


def test_config_argument_quota_and_version(argument_tool: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    @contextmanager
    def pipe(words: list[str], *_args: object, **_options: object) -> Iterator[object]:
        assert Path(words[0]).stem == "quill"
        assert words[1:] == [f"--profile={argument_tool.config_dir}", *load_limits("quill", "ARGUMENTS").ARGUMENTS]
        yield object()

    monkeypatch.setattr(_shared, "open_stdio", pipe)
    reading = check_account(tmp_path, argument_tool)
    assert (reading.state, reading.reason) == ("unknown", "no limit readout")

    def version(_program: str, arguments: list[str], _timeout: int, env: dict[str, str], cwd: Path, **_options: object) -> RunResult:
        assert arguments == [f"--profile={cwd}", "--version"]
        assert env["HOME"] == str(cwd)
        return RunResult(exit_code=0, output="Quill 1.2.3", error="", timed_out=False)

    monkeypatch.setattr(_tool_version, "run_command", version)
    assert _tool_version.host_tool_version("quill") == "1.2.3"

    def install_version(_program: str, arguments: list[str], *, cwd: Path, **_options: object) -> RunResult:
        assert cwd.parent == tmp_path
        assert arguments == [f"--profile={cwd}", "--version"]
        return RunResult(exit_code=0, output="Quill 1.2.3", error="", timed_out=False)

    monkeypatch.setattr(_tool_install, "run_command", install_version)
    assert _tool_install.installed_version(get_tool("quill").install) == "Quill 1.2.3"


def test_config_argument_in_private_checkout(argument_tool: Agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    token = "a" * 32
    root = _exchange.local_run_base(tmp_path) / token
    checkout = root / "repo"
    checkout.mkdir(parents=True)
    (root / "brief.md").touch()
    (root / "staged").write_text("1" * 40, encoding="ascii")
    (root / "launch.json").write_text(json.dumps({"args": ["--headless"], "stdin": False, "mode": "review", "author": ["Fixture", "fixture@example.invalid"]}), encoding="utf-8")
    started = False
    program = tmp_path / "bin" / ("quill.cmd" if os.name == "nt" else "quill")

    @contextmanager
    def own(command: str | list[str], *, cwd: Path, env: dict[str, str], **_kwargs: object) -> Iterator[SimpleNamespace]:
        nonlocal started
        started = True
        assert cwd == checkout
        assert env["LEGION_PRIVATE_CHECKOUT"] == "1"
        assert command == native_command(str(program), [f"--profile={argument_tool.config_dir}", "--headless"])
        yield SimpleNamespace(poll=lambda: 0)

    monkeypatch.setattr(_lifetime, "own", own)
    monkeypatch.setattr(_lifetime, "end_and_confirm", lambda _owned: True)
    supervise(_local_run._context(tmp_path), token, argument_tool.id)
    assert started


@pytest.mark.parametrize(("can_use_container", "can_sign_out"), [(False, False), (True, False), (False, True)])
def test_shared_signin_add_offers_choices(shared_signin_tool: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], can_use_container: bool, can_sign_out: bool) -> None:
    if can_use_container:
        test_tools_index.edit_json(shared_signin_tool, "member.capabilities", ["container"])
    if can_sign_out:
        test_tools_index.edit_json(shared_signin_tool, "signoutArgs", ["logout"])
    home = ["--home", str(tmp_path)]
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    saved = {"schemaVersion": 1, "agents": [{"id": "quill-home", "tool": "quill", "configDir": str(tmp_path / "profile")}]}
    path.write_text(json.dumps(saved), encoding="utf-8")

    assert run([*home, "account", "add"]) == 2
    listed = capsys.readouterr().err
    assert "Already added as quill-home" in listed
    assert "Next: add a local account" in listed
    assert run([*home, "account", "add", "quill", "quill-work", "--yes"]) == 1
    result = capsys.readouterr()
    output = result.out + result.err
    assert "Quill keeps one sign-in for this computer, so quill-home is the only account here. Nothing was changed." in output
    assert "Sign in to quill-home with another account" in output
    assert ("Sign out inside Quill first." in output) is not can_sign_out
    assert ("In the Quill window, type /logout. The app and editor extension share this sign-in." in output) is not can_sign_out
    assert ("It replaces the one in use, also in your own Quill." in output) is can_sign_out
    assert "account signin quill-home" in output
    assert "Keep quill-home as it is" in output
    assert "You need to do nothing." in output
    assert ("Two accounts at the same time are not possible yet." in output) is not can_use_container
    assert ("account add quill --container default" in output) is can_use_container
    assert "Error:" not in output
    assert ("account signin quill-home --switch" in output) is can_sign_out
    assert json.loads(path.read_bytes()) == saved
    assert not (tmp_path / ".legion/agents/quill-work").exists()


@pytest.mark.parametrize("groups", ["two", "three", "two-tools"])
def test_shared_signin_settings_offer_removals(shared_signin_tool: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], groups: str) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    agents = [{"id": f"quill-{name}", "tool": "quill", "configDir": str(tmp_path / name)} for name in ("home", "work")]
    if groups == "three":
        agents.append({"id": "quill-third", "tool": "quill", "configDir": str(tmp_path / "third")})
    if groups == "two-tools":
        test_tools_index.edit_json(shared_signin_tool.parents[1] / "legion-fixture/tool.json", "sharedSignin", True)
        agents.extend({"id": f"fixture-{name}", "tool": "fixture", "configDir": str(tmp_path / f"fixture-{name}")} for name in ("home", "work"))
    home = ["--home", str(tmp_path)]
    path.write_text(json.dumps({"schemaVersion": 1, "agents": [agents[0]]}), encoding="utf-8")
    assert run([*home, "account", "add"]) == 2
    capsys.readouterr()
    backup = tmp_path / ".legion/backup/personalisation.last-good.json"
    good = backup.read_bytes()
    path.write_text(json.dumps({"schemaVersion": 1, "agents": agents}), encoding="utf-8")
    (tmp_path / "work").mkdir()
    with pytest.raises(_settings_io.SettingsError) as error:
        _settings_io.load(tmp_path)
    heading = "three Quill accounts for this computer, quill-home, quill-work and quill-third" if groups == "three" else "two Quill accounts for this computer, quill-home and quill-work"
    assert f"Legion cannot start: your settings have {heading}." in str(error.value)
    assert str(error.value).count("Quill accounts for this computer") == 1
    assert "Only one can work here. Choose the one to keep." in str(error.value)
    assert "What you can do:" in str(error.value)
    assert "Keep quill-home" in str(error.value)
    assert "account remove quill-work" in str(error.value)
    assert "Keep quill-work" in str(error.value)
    assert "account remove quill-home" in str(error.value)
    assert "legion --home " in str(error.value)
    assert "Removing a registration leaves its files and your sign-in in place." in str(error.value)
    for command in (["add"], ["add", "quill", "quill-new"], ["signin", "quill-home"], ["rename", "quill-home", "quill-new"]):
        assert run([*home, "account", *command]) == 1
        output = capsys.readouterr().err
        assert any(line.strip().endswith(" account remove quill-work") for line in output.splitlines())
        assert "Retry:" not in output
    assert run([*home, "status", "--width", "60"]) == 0
    assert any(line.strip().endswith(" account remove quill-work") for line in capsys.readouterr().out.splitlines())
    assert run([*home, "account", "remove", "quill-work"]) == 0
    assert "Config folder kept" in capsys.readouterr().out
    assert (tmp_path / "work").is_dir()
    if groups != "two":
        assert backup.read_bytes() == good
        with pytest.raises(_settings_io.SettingsError):
            _settings_io.load(tmp_path)
        extra = "quill-third" if groups == "three" else "fixture-work"
        assert run([*home, "account", "remove", extra]) == 0
    assert [agent.id for agent in _settings_io.load(tmp_path).agents] == (["quill-home", "fixture-home"] if groups == "two-tools" else ["quill-home"])
    assert backup.read_bytes() == path.read_bytes()


@pytest.mark.parametrize("same_ssh_user", [False, True])
def test_shared_signin_settings_count_each_ssh_user_once(shared_signin_tool: Path, tmp_path: Path, same_ssh_user: bool) -> None:
    test_tools_index.edit_json(shared_signin_tool, "member.capabilities", ["container", "ssh-linux"])
    tool = ToolDescriptor.model_validate_json(shared_signin_tool.read_bytes())
    settings = PersonalisationSettings.model_validate(
        {
            "schemaVersion": 1,
            "workers": [
                {"id": "desk", "identity": "a" * 32, "os": "linux"},
                {"id": "other", "identity": ("a" if same_ssh_user else "b") * 32, "os": "linux"},
            ],
            "agents": [
                {"id": "quill-home", "tool": "quill", "configDir": str(tmp_path / "home")},
                {"id": "quill-box", "tool": "quill", "configDir": str(tmp_path / "box"), "worker": "container"},
                {"id": "quill-box2", "tool": "quill", "configDir": str(tmp_path / "box2"), "worker": "container"},
                {"id": "quill-ssh", "tool": "quill", "worker": "ssh:desk"},
                {"id": "quill-ssh2", "tool": "quill", "worker": "ssh:other"},
            ],
        }
    )
    problems = _validate.settings_reference_problems(settings, [tool])
    # The worker protocol still excludes the fixture tool. The settings rule can check its declaration independently.
    conflicts = [problem["problem"] for problem in problems if "two Quill accounts" in problem["problem"]]
    assert conflicts == (["Legion cannot start: your settings have two Quill accounts for SSH worker desk, quill-ssh and quill-ssh2."] if same_ssh_user else [])


def test_shared_signin_is_optional(shared_signin_tool: Path, tmp_path: Path) -> None:
    data = json.loads(shared_signin_tool.read_bytes())
    data.pop("sharedSignin")
    tool = ToolDescriptor.model_validate(data)
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [{"id": f"quill-{name}", "tool": "quill", "configDir": str(tmp_path / name)} for name in ("home", "work")]})
    assert _validate.settings_reference_problems(settings, [tool]) == []


@pytest.mark.usefixtures("shared_signin_tool")
def test_non_subscription_accounts_do_not_share_the_signin(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    stock = {"id": "quill-home", "tool": "quill", "configDir": str(tmp_path / "home")}
    provider = {"kind": "foundry", "endpoint": "https://example.invalid", "default": "model", "deployments": [{"name": "model"}]}
    api = {"id": "quill-api", "tool": "quill", "configDir": str(tmp_path / "api"), "provider": provider}
    tool = get_tool("quill")
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [api]})
    assert _validate.shared_signin_account(settings, tool, resolve_worker(settings, None)) is None
    settings.agents.append(Agent.model_validate(stock))
    assert [problem["problem"] for problem in _validate.settings_reference_problems(settings, [tool])] == ["Account quill-api (agents[0]) provider: the tool does not support Foundry"]
    path.write_text(json.dumps({"schemaVersion": 1, "agents": [stock]}), encoding="utf-8")
    assert run(["--home", str(tmp_path), "account", "add", "quill", "quill-api", "--provider", "foundry", "--endpoint", "https://example.invalid"]) == 1
    assert "does not support Foundry" in capsys.readouterr().err


@pytest.mark.usefixtures("shared_signin_tool")
def test_shared_signin_rechecks_before_profile_writes(tmp_path: Path) -> None:
    request = _accounts.profile_request(tmp_path, _settings_io.load_or_empty(tmp_path), "quill", "quill-work", None)
    home = _accounts.profile_request(tmp_path, _settings_io.load_or_empty(tmp_path), "quill", "quill-home", None)
    _accounts.record_profile(tmp_path, home, None, Mock())
    prepare = Mock()
    with pytest.raises(_accounts.AccountError, match="Run the add command again to see your choices"):
        _accounts.record_profile(tmp_path, request, None, prepare)
    prepare.assert_not_called()


@pytest.fixture
def page_tool(packaged_fixture: Path, generator: ModuleType, tmp_path: Path, request: pytest.FixtureRequest) -> Agent:
    test_tools_index.write_page_tool(packaged_fixture / "plugins/legion", request.param)
    runner = CliRunner()
    result = runner.invoke(generator.main)
    assert result.exit_code == 0, result.output
    result = runner.invoke(generator.main, ["--check"])
    assert result.exit_code == 0, result.output
    tool = get_tool("quill")
    letters = FinishedLettersOption(tmp_path, PostClient(Mock(), tmp_path), color=False)
    access, role, letters_group, service_group = OptionsPage(tmp_path, [tool], letters, color=False).groups()
    assert access.heading == "Local members"
    assert role.heading == request.param.removesuffix(" only")
    assert [row.label.text.strip() for row in role.actions] == ["Quill", "Mode" if request.param == "Member only" else "No options"]
    assert letters_group.heading == "Letters"
    assert service_group.heading == "Service"
    program = tmp_path / "bin/quill"
    program.parent.mkdir(exist_ok=True)
    program.touch()
    profile = tmp_path / ".legion/agents/quill-a"
    profile.mkdir(parents=True)
    agent = Agent.model_validate({"id": "quill-a", "tool": "quill", "configDir": str(profile), "command": str(program)})
    write_settings(tmp_path, agent)
    return agent


def install_page_plugin(agent: Agent, checkout: Path, monkeypatch: pytest.MonkeyPatch) -> _plugins.InstallResult:
    # A fake Quill that answers the page's plugin commands with the page's listing keys.
    entry = _catalog.catalog_tool(_catalog.load_catalog(checkout, "release"), agent.tool)
    installed = Path(agent.config_dir) / (entry.plugin.installed_root or "plugins/cache/legion")
    state = {"registered": False}

    def quill(_program: str, args: list[str], **_options: object) -> RunResult:
        rows: list[dict[str, object]] = []
        if args == [*entry.plugin.marketplace_add[:-1], checkout.as_posix()]:
            state["registered"] = True
        elif args == entry.plugin.install:
            shutil.copytree(checkout / "plugins/legion", installed)
        elif args == entry.plugin.marketplace_list and state["registered"]:
            rows = [{"name": "ps-legion-marketplace", "path": str(checkout)}]
        elif args == entry.plugin.list_command and installed.is_dir():
            rows = [{"id": "legion@ps-legion-marketplace", "enabled": True}]
        return RunResult(exit_code=0, output=json.dumps(rows), error="", timed_out=False)

    monkeypatch.setattr(_plugins, "run_command", quill)
    source = _plugins.Source.resolve(checkout, "release", True)
    return _plugins.install(entry, Path(agent.config_dir), source, lambda _line: None)


def check_page_quota(agent: Agent, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The starter reader reports unknown capacity instead of failing the check.
    @contextmanager
    def pipe(*_args: object, **_options: object) -> Iterator[object]:
        yield object()

    monkeypatch.setattr(_shared, "open_stdio", pipe)
    reading = check_account(home, agent)
    assert (reading.state, reading.reason) == ("unknown", "no limit readout")


def guardian_repo(home: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    # An orchestrated repository with a build worktree, opened by a Guardian launch.
    repo, worktree = home / "repo", home / "worktree"
    repo.mkdir()
    git = shutil.which("git")
    assert git is not None

    def run(*words: str) -> None:
        subprocess.run([git, "-C", str(repo), *words], check=True, capture_output=True, timeout=20)

    run("init", "--quiet", "--template=")
    (repo / ".gitignore").write_text("/.legion/temp/\n", encoding="utf-8")
    write_orchestrated_scaffold(repo)
    run("add", ".gitignore", ".legion")
    run("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "initial")
    run("worktree", "add", "-qb", "fixture", str(worktree))
    seed_guardian(home, "guardian-a", "# Guardian\n")
    authorize(repo, monkeypatch, home=home)
    (worktree / ".legion/temp").mkdir(parents=True)
    (worktree / ".legion/temp/brief.md").write_text("# Task\n\nRead the code.\n", encoding="utf-8")
    return repo, worktree


def member_request(repo: Path, worktree: Path, agent: Agent) -> Request:
    return Request(
        id=f"{agent.tool}-run",
        repo=repo,
        worktree=worktree,
        account=agent.id,
        brief=worktree / ".legion/temp/brief.md",
        report=worktree / ".legion/temp/report.md",
        intent="Check the example.",
        task="Example",
        kind="check",
    )


@pytest.mark.parametrize("page_tool", ["Overseer only"], indirect=True)
@pytest.mark.usefixtures("sample")
def test_page_overseer_example(page_tool: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert get_tool(page_tool.tool).can_lead("local")
    assert get_tool(page_tool.tool).member is None
    assert install_page_plugin(page_tool, packaged_fixture, monkeypatch).summary.startswith("installed legion ")
    check_page_quota(page_tool, tmp_path, monkeypatch)

    repo, worktree = guardian_repo(tmp_path, monkeypatch)
    command = Mock(return_value=RunResult(exit_code=0, output="", error="", timed_out=False))
    monkeypatch.setattr(_wake, "run_command", command)

    def account(_agent: Agent, words: list[str], home: Path, *, launch_id: str, before_start: Callable[[dict[str, str]], None], **_options: object) -> int:
        before_start({LAUNCH_ID: launch_id})
        receipt = read_guardian_launch(home, launch_id)
        assert receipt is not None
        assert receipt.thread
        assert words == ["--session-id", receipt.thread, "--prompt", "start overseer"]
        warnings: list[str] = []
        assert _wake.wake(receipt, "Read Inbox.", home, warnings.append)
        assert not warnings
        assert command.call_args.args == (page_tool.command, ["queue", "--thread", receipt.thread, "--message", "Read Inbox."])
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    assert run(["--home", str(tmp_path), "--repo", str(repo), "--guardian", "guardian-a", "--account", page_tool.id]) == 0
    command.assert_called_once()

    class ReachedChildError(Exception):
        pass

    def before_start(environment: dict[str, str]) -> None:
        assert environment["LEGION_LAUNCH_ID"] == "b" * 32
        raise ReachedChildError

    with pytest.raises(ReachedChildError):
        _launch.run_account_result(page_tool, ["--prompt", "start overseer"], tmp_path, cwd=repo, guardian="guardian-a", launch_id="b" * 32, before_start=before_start)
    # A full start cleans the fake receipt and creates the owner's notes.
    authorize(repo, monkeypatch, home=tmp_path)
    with pytest.raises(DispatchError, match="cannot run as a member"):
        start(Stores(tmp_path), member_request(repo, worktree, page_tool), fixture_caller(tmp_path))


@pytest.mark.parametrize("page_tool", ["Member only"], indirect=True)
@pytest.mark.usefixtures("sample")
def test_page_member_example(page_tool: Agent, packaged_fixture: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert get_tool(page_tool.tool).member is not None
    assert get_tool(page_tool.tool).overseer is None
    assert install_page_plugin(page_tool, packaged_fixture, monkeypatch).summary.startswith("installed legion ")
    check_page_quota(page_tool, tmp_path, monkeypatch)

    repo, worktree = guardian_repo(tmp_path, monkeypatch)
    assert run(["--home", str(tmp_path), "--repo", str(repo), "--guardian", "guardian-a", "--account", page_tool.id]) == 1
    assert "cannot oversee" in capsys.readouterr().err
    monkeypatch.setattr(_admit, "spawn_detached", lambda *_args, **_options: None)
    request = member_request(repo, worktree, page_tool)
    start(Stores(tmp_path), request, fixture_caller(tmp_path))
    row = _journal.get(tmp_path, request.id)
    assert row is not None
    launch = json.loads(row["launch"])
    layout = run_layout(_exchange.local_run_base(tmp_path), launch["run_token"])
    assert launch["args"] == ["--headless", f"Read the task in {layout.brief} and write the report to {layout.report}."]
    assert launch["stdin"] is False
    assert json.loads(row["request"])["fallback"] == str(request.report)
    process = psutil.Process()
    assert _journal.claim(tmp_path, request.id, process.pid, process.create_time())
    assert _journal.finish(tmp_path, request.id, process.pid, "done", exit_code=0, session_id="13131313-1313-1313-1313-131313131313", settlement_cleanup=True, result_collected=True)
    with pytest.raises(DispatchError, match="quill plan failed: resume is not supported"):
        start(Stores(tmp_path), request.model_copy(update={"id": "again", "resume": request.id}), fixture_caller(tmp_path))


@pytest.mark.parametrize(
    ("member", "overseer", "keys", "damaged_schemas", "member_args", "overseer_args", "access", "expected_mode"),
    [
        ({"mode": "Full access"}, {}, "", False, [], [], "Limited", "Limited"),
        ({"mode": "Limited"}, {}, "", False, [], [], None, "Limited"),
        ({"format": "compact"}, {"compact": True}, "", False, ["--compact"], ["--compact"], None, "Full access"),
        ({"format": "removed"}, {"compact": "removed", "old_option": True}, "", False, [], [], None, "Full access"),
        # A tool that offers no mode gets none.
        ({"format": "compact"}, {"compact": True}, "", True, [], [], "Limited", None),
        # On the Options page: go down to the member choice, pick compact, then turn the overseer switch.
        ({}, {}, "\x1b[B\r\x1b[B\r\x1b[B\x1b[B\r\x1b", False, ["--compact"], ["--compact"], None, "Full access"),
    ],
)
def test_fixture_plans_use_saved_role_options(
    sample: Agent,
    packaged_fixture: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    member: dict[str, object],
    overseer: dict[str, object],
    keys: str,
    damaged_schemas: bool,
    member_args: list[str],
    overseer_args: list[str],
    access: str | None,
    expected_mode: str | None,
) -> None:
    if damaged_schemas:
        for role in ("member", "overseer"):
            (packaged_fixture / f"plugins/legion/skills/legion-fixture/{role}.options.json").write_text("{", encoding="utf-8")
    program = tmp_path / "bin" / EXECUTABLE
    program.parent.mkdir()
    program.touch()
    sample = sample.model_copy(update={"command": str(program)})
    write_settings(tmp_path, sample)
    test_tools_index.edit_json(settings_path(tmp_path), "tool_options", {"member": {sample.tool: member}, "overseer": {sample.tool: overseer}})
    if access is not None:
        test_tools_index.edit_json(settings_path(tmp_path), "member_mode", access)
    if keys:
        tool = _validate.load_tool_descriptor(sample.tool)
        assert tool is not None
        with terminal(monkeypatch, keys, rows=40):
            letters = FinishedLettersOption(tmp_path, PostClient(Mock(), tmp_path), color=False)
            OptionsPage(tmp_path, [tool], letters, color=False).show()
    repo, worktree = guardian_repo(tmp_path, monkeypatch)
    monkeypatch.setattr(_admit, "spawn_detached", lambda *_args, **_options: None)
    role_script = Mock(wraps=_admit.run_role_script)
    monkeypatch.setattr(_admit, "run_role_script", role_script)
    request = member_request(repo, worktree, sample)
    start(Stores(tmp_path), request, fixture_caller(tmp_path))
    sent = role_script.call_args.args[3]["options"]
    assert sent.get("mode") == expected_mode
    row = _journal.get(tmp_path, request.id)
    assert row is not None
    assert json.loads(row["request"])["fallback"] == f"{request.report}.stdout.md"
    launch = json.loads(row["launch"])
    layout = run_layout(_exchange.local_run_base(tmp_path), launch["run_token"])
    assert launch["args"] == ["work", *member_args, "--brief", str(layout.brief)]

    captured: list[list[str]] = []

    def account(_agent: Agent, words: list[str], _home: Path, **_options: object) -> int:
        captured.append(words)
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    assert run(["--home", str(tmp_path), "--repo", str(repo), "--guardian", "guardian-a", "--account", sample.id]) == 0
    assert captured == [["studio", *overseer_args, "start overseer"]]


@pytest.mark.usefixtures("client_environment", "sample")
def test_fixed_member_registration(packaged_fixture: Path, tmp_path: Path, generator: ModuleType, capsys: pytest.CaptureFixture[str]) -> None:
    descriptor = packaged_fixture / "plugins/legion/skills/legion-fixture/tool.json"
    data = json.loads(descriptor.read_bytes())
    for key in ("plugin", "configEnv", "overseer", "identityEnvironment"):
        del data[key]
    data.update(foundry=None, loginFiles={}, sharedSignin=True)
    descriptor.write_text(json.dumps(data), encoding="utf-8")
    assert FOURTH not in {row["id"] for row in json.loads(generator.render_tools_index(descriptor.parents[1]))["tools"]}

    def add(name: str) -> int:
        return _account_add.add_account(tmp_path, FOURTH, name, "local", yes=True, source=None)

    assert add("solo") == 0
    (agent,) = _settings_io.load(tmp_path).agents
    assert not Path(agent.config_dir).exists()
    for scratch in (None, tmp_path):
        environment = account_command(agent, tmp_path).environment({"HOME": "unchanged"}, probe=scratch)
        assert environment["HOME"] == "unchanged"
        assert str(agent.config_dir) not in environment.values()
    settings = _settings_io.load(tmp_path)
    checks = Checks("legion")
    (status,) = account_status(tmp_path, settings, [get_tool(FOURTH)], checks)
    assert status.legion_version
    assert not status.can_lead
    assert not checks.issues
    changes = Plan("update")
    KnowledgePlanner(changes, tmp_path, settings, _catalog.load_catalog(PLUGIN.parents[1], "release")).add_steps(settings.agents, True, include_hub=False)
    assert not changes.steps
    assert not changes.failures
    assert add("solo") == 0
    assert add("second") == 1
    assert "Keep solo as it is" in capsys.readouterr().out
    remove(tmp_path, "solo")
    assert not _settings_io.load(tmp_path).agents
    assert (tmp_path / "bin" / EXECUTABLE).exists()
