from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import dispatch_fakes
import psutil
import pytest
from app_fakes import make_link
from cli_runner import run
from cli_runner import terminal as terminal_keys
from launch_fakes import (
    fixture_caller,
    launch_payload,
    seed_guardian,
    start_prepared,
    write_guardian_registration,
)
from launcher_fakes import recording_cli, write_executable
from legion.core import (
    _home,
    _launch_record,
    _plugin,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._launch_writer import publish_launch
from legion.core._place import find_place
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.hook._hook import mode_text
from legion.services import limits
from legion.services.accounts import _launch, _overseer_eligibility
from legion.services.accounts._accounts import get_tool
from legion.services.channels import (
    _channel,
    _inbox,
    _listener,
    _receivers,
    _telegram,
)
from legion.services.context._context import required_reads
from legion.services.dispatch import _admit, _journal
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_delete import delete_guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch import _start
from legion.services.launch._plan import LaunchPlan, build_plan, prepare_launch
from legion.services.launch._request import LaunchRequest
from legion.services.launch._session import prepare_continuation
from legion.services.repository import _repository
from legion.services.sessions._session import Session
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores
from legion.services.strategy import StrategyError, backlog_list
from pydantic import JsonValue
from settings_fakes import save_settings
from strategy_fixtures import write_strategy
from waiting import eventually

TELEGRAM_SETUP = "restore this bot's token privately. For a new binding, run legion --pair <id> on an eligible pairing account, save the token in the named file, then run it again"
THREAD = "12345678-1234-1234-1234-123456789abc"


def test_guardian_without_duties_requires_a_terminal(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    folder = GuardianStore(home).guardian_profile("fixture").parent
    (folder / "guardian.json").unlink(missing_ok=True)
    scripted_input(monkeypatch, "", terminal=False)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "copilot-a", "--no-channel"]) == 1
    assert "Run legion --guardian fixture in a terminal" in capsys.readouterr().err
    assert not (folder / "guardian.json").exists()


def test_launcher_lists_and_refuses_a_guardian_with_a_broken_record(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    record = GuardianStore(home).guardian_profile("fixture").with_name("guardian.json")
    record.write_text('{"name":"Fixture","duties":["developer"],}', encoding="utf-8")
    with terminal_keys(monkeypatch, "\r") as screen:
        assert run(["--home", str(home), "--repo", str(repo), "--account", "copilot-a", "--no-channel"]) == 1
    assert "fixture" in screen.getvalue()
    assert "fixture/guardian.json is unreadable. Fix: Restore a regular guardian.json" in capsys.readouterr().err


@pytest.mark.integration
def test_existing_guardian_gets_details_once_without_changing_its_id(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    profile = GuardianStore(home).guardian_profile("fixture")
    metadata = profile.with_name("guardian.json")
    metadata.unlink()
    profile.with_name("notes.md").unlink()
    settings = _home.settings_path(home).read_bytes()
    with terminal_keys(monkeypatch, f"\r\r{'x' * 121}\r\x15{'é' * 120}\r") as screen:
        assert run(["--home", str(home), "--repo", str(repo), "--account", "copilot-a", "--no-channel"]) == 0
    assert "Guardian name" in screen.getvalue()
    assert "Press Enter to use Fixture." in screen.getvalue()
    assert json.loads(metadata.read_bytes()) == {"name": "Fixture", "duties": ["é" * 120]}
    assert profile.read_text(encoding="utf-8") == "# Fixture\n"
    assert profile.with_name("notes.md").read_text(encoding="utf-8") == ""
    assert _home.settings_path(home).read_bytes() == settings
    assert json.loads(recording_account.read_bytes())["receipt"]["guardian"] == "fixture"
    scripted_input(monkeypatch, "", terminal=False)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "copilot-a", "--no-channel"]) == 0


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    save_settings(
        home,
        PersonalisationSettings.model_validate(
            {
                "schemaVersion": 1,
                "agents": [{"id": f"{tool}-a", "tool": tool, "configDir": f"~/{tool}"} for tool in ("claude", "codex", "copilot")],
                "channels": [{"id": "main", "kind": "telegram", "target": "123", "guardian": "fixture"}],
            }
        ),
    )
    return home


@pytest.fixture(scope="session")
def initialized_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    # Run git init once per run; each test copies the result.
    repo = tmp_path_factory.mktemp("initialized-repo") / "my project"
    repo.mkdir()
    git = shutil.which("git")
    assert git
    subprocess.run([git, "-C", str(repo), "init", "--quiet"], check=True)
    return repo


@pytest.fixture
def repo(tmp_path: Path, home: Path, initialized_repo: Path) -> Path:
    repo = tmp_path / "my project"
    shutil.copytree(initialized_repo, repo)
    for name in _home.REQUIRED_FILES:
        (repo / ".legion" / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / ".legion" / name).write_text('{"schemaVersion":1}' if name.endswith(".json") else "", encoding="utf-8")
    seed_guardian(home, "fixture", "# Fixture\n")
    return repo


@pytest.fixture
def unconfigured_repo(repo: Path) -> Path:
    (repo / ".legion/configuration/project.json").unlink()
    return repo


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, LaunchPlan]]:
    calls: list[tuple[Path, LaunchPlan]] = []

    def start(launch: LaunchPlan, **_options: object) -> int:
        calls.append((launch.folder, launch))
        return 0

    monkeypatch.setattr(_start, "start_launch", start)
    return calls


AccountCall = tuple[str, list[str], Path, Path, dict[str, str], dict[str, Path]]


# The in-place launch goes through legion's account launch; record what it was given.
def fake_account(monkeypatch: pytest.MonkeyPatch, code: int, fails: bool = False) -> list[AccountCall]:
    calls: list[AccountCall] = []

    def account(account: str | Agent, arguments: list[str], home: Path, *, cwd: Path, environment: dict[str, str], guardian: str, launch_id: str, channels: dict[str, Path], **_kwargs: object) -> int:
        assert guardian
        assert len(launch_id) == 32
        calls.append((account.id if isinstance(account, Agent) else account, arguments, home, cwd, environment, channels))
        if fails:
            raise OSError("fixture failed")
        assert callable(_kwargs["after_start"])
        _kwargs["after_start"]()
        return code

    monkeypatch.setattr(_start, "run_account", account)
    monkeypatch.setattr(_launch, "run_account", account)
    return calls


def saved_launch(repo: Path, home: Path) -> Session:
    return next(session for session in SessionStore(home).list_sessions(pytest.fail) if session.guardian == "fixture" and session.conversations and session.conversations[0].folder == repo.resolve())


def seed_session(home: Path, repo: Path, account: str, thread: str = "", *, guardian: str = "fixture") -> Session:
    tool = account.split("-", 1)[0]
    session = SessionStore(home).create_session(guardian, tool, account, repo, thread=thread)
    return session


def codex_transcript(home: Path, thread: str) -> None:
    folder = home / "codex/sessions/2026/01/01"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"rollout-fixture-{thread}.jsonl").touch()


def use_python_account(home: Path) -> None:
    save_settings(
        home,
        PersonalisationSettings.model_validate({"schemaVersion": 1, "channels": [], "agents": [{"id": "copilot-a", "tool": "copilot", "configDir": "~/copilot", "command": sys.executable}]}),
    )


def scripted_input(monkeypatch: pytest.MonkeyPatch, answers: str, *, terminal: bool = True) -> None:
    stream = io.StringIO(answers)
    monkeypatch.setattr(stream, "isatty", lambda: terminal)
    monkeypatch.setattr(sys, "stdin", stream)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: terminal)


@pytest.fixture
def recording_account(home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    log = tmp_path / "record.json"
    program = recording_cli(tmp_path / "bin", log)
    settings = _settings_io.load(home)
    for agent in settings.agents:
        agent.command = str(program)
    save_settings(home, settings)
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name, **options: None if name == "wt" else real_which(name, **options))
    return log


@pytest.mark.integration
def test_launch_preserves_linked_home_in_child_environment(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    linked_home = home.with_name("linked-home")
    make_link(linked_home, home)
    scripted_input(monkeypatch, "", terminal=False)

    assert run(["--home", str(linked_home), "--repo", str(repo), "--guardian", "fixture", "--account", "claude-a", "--no-channel"]) == 0

    environment = json.loads(recording_account.read_bytes())["environment"]
    assert environment["LEGION_HOME"] == str(linked_home)
    assert environment["CLAUDE_CONFIG_DIR"] == str(linked_home / "claude")
    assert environment["TELEGRAM_STATE_DIR"] == str(linked_home / ".legion/channels/telegram/.none")


def renamed_channel(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plugin = tmp_path / "plugin"
    skills = plugin / "skills"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", skills)
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    fixture = Path(__file__).resolve().parents[2] / "fixtures/channels/legion-fixture-renamed"
    shutil.copytree(fixture, skills / fixture.name)
    settings = _settings_io.load(home)
    settings.channels[0].kind = "fixture-renamed"
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    save_settings(home, settings)


@pytest.mark.integration
def test_channel_and_no_channel_together_refuse(repo: Path, home: Path, recording_account: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(home), "--repo", str(repo), "--account", "claude-a", "--channel", "main", "--no-channel"]) == 1
    assert capsys.readouterr().err.splitlines() == ["Error: choose --channel or --no-channel, not both"]
    assert not recording_account.exists()
    assert not SessionStore(home).sessions_folder().exists()


@pytest.mark.integration
@pytest.mark.parametrize("change", ["owner", "kind"])
def test_prepared_admission_refuses_when_the_row_changed_after_build(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, change: str) -> None:
    shutil.rmtree(GuardianStore(home).guardian_profile("fixture").parent)
    token = home / ".legion/channels/telegram/main/.env"
    token.parent.mkdir(parents=True)
    token.touch()
    settings = _settings_io.load(home)
    if change == "kind":
        # The captured entry will run with the descriptor from this disposable plugin copy.
        renamed_channel(home, tmp_path, monkeypatch)
        save_settings(home, settings)
    original_start = _start.start_launch
    prepared = []
    with monkeypatch.context() as preparation:
        preparation.setattr(_start, "start_launch", lambda launch, **_options: prepared.append(launch) or 0)
        with terminal_keys(monkeypatch, "Fixture\rdeveloper\rPlain\r", "1\n"):
            assert run(["--home", str(home), "--repo", str(repo), "--account", "claude-a"]) == 0
    [launch] = prepared
    settings.channels[0] = settings.channels[0].model_copy(update={"guardian": "other"} if change == "owner" else {"kind": "fixture-renamed"})
    save_settings(home, settings)
    with pytest.raises(OverseerError, match="channel settings changed since this launch was prepared"):
        original_start(launch, stores=Stores(home))
    assert not recording_account.exists()
    assert not GuardianStore(home).guardian_profile("fixture").exists()
    assert not list(_home.run_folder(home).glob("*.pid"))
    assert not list(_home.run_folder(home).glob("*.launch"))
    assert not SessionStore(home).sessions_folder().exists()
    assert not (home / ".legion/channels/fixture-renamed").exists()


@pytest.mark.integration
@pytest.mark.parametrize(("kind", "filename"), [("telegram", "bot.pid"), ("telegram", "listener.pid"), ("fixture-renamed", "one.pid"), ("fixture-renamed", "two.pid")])
@pytest.mark.parametrize("contents", ["live", "stale", "garbage", "unreadable"])
def test_live_receiver_pid_of_either_tool_refuses_with_the_declared_file_name(
    repo: Path,
    home: Path,
    recording_account: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    kind: str,
    filename: str,
    contents: str,
) -> None:
    if kind != "telegram":
        renamed_channel(home, tmp_path, monkeypatch)
    token = home / f".legion/channels/{kind}/main" / (".env" if kind == "telegram" else "secret.txt")
    token.parent.mkdir(parents=True)
    token.touch()
    path = token.with_name(filename)
    if contents == "unreadable":
        path.mkdir()
    else:
        path.write_text({"live": str(os.getpid()), "stale": "4294967295", "garbage": "unknown"}[contents], encoding="utf-8")
    arguments = ["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "claude-a"]
    code, error = run(arguments), capsys.readouterr().err
    if contents == "unreadable":
        assert code == 1
        message = f"cannot read {path}"
        assert error.splitlines()[-1] == f"Error: {message}"
        assert not recording_account.exists()
        assert not SessionStore(home).sessions_folder().exists()
    else:
        assert code == 0
        assert recording_account.exists()
        if contents == "live":
            reason = f"{path} names live process {os.getpid()}. Close that receiver, or delete the file if none runs."
            assert f"channel main is busy; starting without it. {reason}" in error.splitlines()
            assert json.loads(recording_account.read_bytes())["receipt"]["channel"] == ""
            with terminal_keys(monkeypatch, "\r"):
                assert run(["--home", str(home), "--repo", str(repo), "--tool", "claude", "--channel", "main"]) == 1
            assert capsys.readouterr().err.splitlines()[-1] == f"Error: {reason}"


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["claude", "codex"])
@pytest.mark.parametrize("kind", ["telegram", "fixture-renamed"])
def test_missing_token_skips_a_default_channel_and_refuses_a_required_one(
    repo: Path, home: Path, recording_account: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str, kind: str
) -> None:
    if kind != "telegram":
        renamed_channel(home, tmp_path, monkeypatch)
    token = home / f".legion/channels/{kind}/main" / (".env" if kind == "telegram" else "secret.txt")
    real_popen = subprocess.Popen

    def child(words: list[str], **kwargs: Any) -> Any:
        assert words[5:7] != ["channel", "listen"]
        return real_popen(words, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", child)
    command = ["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", f"{tool}-a"]
    assert run([*command, "--channel", "main"]) == 1
    setup = TELEGRAM_SETUP if kind == "telegram" else "configure the fixture"
    assert capsys.readouterr().err.splitlines()[-1] == f"Error: {token} is missing; {setup}"
    assert not token.parent.exists()
    assert not SessionStore(home).sessions_folder().exists()
    assert not recording_account.exists()
    assert run(command) == 0
    assert f"Starting without channel main. {token} is missing; {setup}" in capsys.readouterr().err
    assert json.loads(recording_account.read_bytes())["receipt"]["channel"] == ""


@pytest.mark.integration
def test_admitted_folder_reaches_the_claude_child(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(home / "decoy"))
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "claude-a"]) == 0
    record = json.loads(recording_account.read_text(encoding="utf-8"))
    assert record["environment"]["TELEGRAM_STATE_DIR"] == str(folder)
    assert record["receipt"].get("channel") == "main"
    assert not _launch_record.launch_path(home, record["environment"]["LEGION_LAUNCH_ID"]).exists()


@pytest.mark.integration
def test_continued_session_uses_its_repository_and_guardians_channel(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings = _settings_io.load(home)
    settings.agents = settings.agents[:1]
    settings.channels = []
    save_settings(home, settings)
    monkeypatch.chdir(repo)
    args = ["--home", str(home), "--guardian", "fixture"]
    with terminal_keys(monkeypatch):
        assert run([*args, "--no-channel", "--argument=--verbose"]) == 0
    first = json.loads(recording_account.read_text(encoding="utf-8"))
    session = first["argv"][1]
    project = home / "claude/projects/project"
    project.mkdir(parents=True)
    (project / f"{session}.jsonl").touch()
    short_id = first["receipt"]["sessionId"]
    assert SessionStore(home).read(short_id).conversations[0].thread == session
    assert first["receipt"]["channel"] == ""
    assert run(["--home", str(home), "channel", "add", "--id", "main", "--kind", "telegram", "--target", "123", "--guardian", "fixture"]) == 0
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".env").touch()

    monkeypatch.chdir(repo.parent)
    assert run(["--home", str(home), "--session", short_id]) == 0
    record = json.loads(recording_account.read_text(encoding="utf-8"))
    assert record["receipt"]["repo"] == str(repo)
    assert record["cwd"] == str(repo)
    assert record["argv"][:4] == ["--resume", session, "--name", "fixture · my project"]
    assert "--verbose" not in record["argv"]
    assert record["receipt"]["sessionId"] == short_id
    assert record["receipt"]["channel"] == "main"
    assert record["environment"]["TELEGRAM_STATE_DIR"] == str(folder)
    assert "no longer available" not in capsys.readouterr().err


@pytest.mark.integration
def test_status_warns_once_per_tool_default_token_folder(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings = _settings_io.load(home)
    settings.agents.append(settings.agents[0].model_copy(update={"id": "claude-b", "config_dir": "~/.claude"}))
    save_settings(home, settings)
    tokens = [home / name / "channels/telegram/.env" for name in ("claude", ".claude", "codex")]
    for token in [*tokens, home / ".legion/channels/telegram/main/.env", home / "copilot/channels/telegram/.env"]:
        token.parent.mkdir(parents=True)
        token.write_bytes(b"\xff fixture")
    monkeypatch.chdir(repo)
    args = ["--home", str(home)]

    assert run([*args, "channel", "list", "--json"]) == 0
    warnings = json.loads(capsys.readouterr().out)["warnings"]
    token_warnings = [line for line in warnings if "holds a bot token outside Legion" in line]
    assert len(token_warnings) == len(tokens)
    assert all(any(line.startswith(str(token)) for line in token_warnings) for token in tokens)
    assert run([*args, "channel", "list"]) == 0
    output = capsys.readouterr().err
    assert all(output.count(line) == 1 for line in token_warnings)


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["connected", "console", "resume"])
def test_receipt_names_the_admitted_channel_before_the_listener_starts(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    real_popen = subprocess.Popen
    listener_receipts = []
    menu_calls = []

    def bot(_token: str, method: str, _fields: dict[str, str], _files: list[tuple[str, Path]]) -> JsonValue:
        menu_calls.append(method)
        return [] if method == "getMyCommands" else True

    def child(words: list[str], **kwargs: Any) -> Any:
        if words[1:3] == ["-m", "legion.cli"] and words[5:7] == ["channel", "listen"]:
            assert menu_calls == ["getMyCommands", "setMyCommands"]
            [registration] = _home.run_folder(home).glob("*.pid")
            launch_id = registration.read_text(encoding="utf-8").splitlines()[3]
            path = _launch_record.launch_path(home, launch_id)
            assert kwargs["env"]["LEGION_LAUNCH_ID"] == launch_id
            listener_receipts.append(json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None)
            return real_popen([sys.executable, "-c", "pass"], **kwargs)
        return real_popen(words, **kwargs)

    monkeypatch.setattr(_telegram, "call_bot", bot)
    monkeypatch.setattr(subprocess, "Popen", child)
    if mode == "resume":
        saved = write_saved_launch(repo, home, account="codex-a")
        assert run(["--home", str(home), "--session", saved.id]) == 0
    else:
        assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "codex-a", *(["--no-channel"] if mode == "console" else [])]) == 0
    recorded = json.loads(recording_account.read_text(encoding="utf-8"))
    receipt = recorded["receipt"]
    assert receipt.get("channel") == ("" if mode == "console" else "main")
    if mode == "console":
        assert menu_calls == []
        assert recorded["environment"]["TELEGRAM_STATE_DIR"] == str(folder.with_name(".none"))
    assert listener_receipts == ([] if mode == "console" else [receipt])
    if mode == "resume":
        assert receipt["launchId"] != "a" * 32
        arguments = recorded["argv"]
        assert arguments[arguments.index("resume") + 1] == THREAD


@pytest.mark.integration
@pytest.mark.parametrize("create", [False, True])
def test_fast_start_selects_or_creates_a_guardian_without_repository_setup(
    repo: Path,
    home: Path,
    recording_account: Path,
    monkeypatch: pytest.MonkeyPatch,
    create: bool,
) -> None:
    monkeypatch.chdir(repo)
    words = ["--home", str(home), "--no-channel", "--tool", "copilot"]
    if create:
        shutil.rmtree(repo / ".legion")
    keys = "\x1b[B\rSentinel\rdeveloping tools\rKeep it short.\r" if create else "\r"
    with terminal_keys(monkeypatch, keys) as screen:
        assert run(words) == 0
    first = screen.getvalue()
    assert "Which Guardian?" in first
    assert first.index("fixture · developer") < first.index("+ New Guardian")
    assert recording_account.is_file()
    if create:
        assert "Guardian id: sentinel" in first
        assert "Guardian id [" not in first
        assert not (repo / ".legion").exists()
        profile = home / ".legion/guardians/sentinel/profile.md"
        assert profile.read_text(encoding="utf-8") == "# Sentinel\n\n## Persona and tone\nKeep it short.\n"

    recording_account.unlink()
    with terminal_keys(monkeypatch) as screen:
        assert run([*words, "--guardian", "sentinel" if create else "fixture", "--account", "copilot-a"]) == 0
    assert recording_account.is_file()
    assert screen.getvalue() == ""


@pytest.mark.integration
@pytest.mark.parametrize(
    ("keys", "answers", "question"),
    [
        ("Sentinel\rdeveloper\r", "", "Persona and tone"),
        ("Sentinel\rdeveloping tools\rKeep it short.\r", "1\n", "Which account should Sentinel use?"),
    ],
)
def test_cancelling_fast_start_leaves_an_unprepared_repo_untouched(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    keys: str,
    answers: str,
    question: str,
) -> None:
    shutil.rmtree(repo / ".legion")
    shutil.rmtree(home / ".legion/guardians")
    exclude = repo / ".git/info/exclude"
    before = exclude.read_bytes()
    monkeypatch.chdir(repo)
    keys = "\r" + keys
    with terminal_keys(monkeypatch, keys, answers) as screen:
        assert run(["--home", str(home)]) == 1
    assert "Guardian name" in screen.getvalue()
    assert "+ New Guardian" not in screen.getvalue()
    assert question in screen.getvalue() + capsys.readouterr().out
    assert not (repo / ".legion").exists()
    assert not (home / ".legion/guardians").exists()
    assert not SessionStore(home).sessions_folder().exists()
    assert exclude.read_bytes() == before


@pytest.mark.integration
@pytest.mark.parametrize(
    ("name_input", "name", "guardian", "taken"),
    [
        (" North!  Star 42 ", "North!  Star 42", "north-star-42", ()),
        ("Fixture", "Fixture", "fixture-2", ()),
        ("Fixture", "Fixture", "fixture-3", ("fixture-2",)),
        ("", "Guardian", "guardian", ()),
        ("Страж", "Страж", "guardian", ()),
        ("Страж", "Страж", "guardian-2", ("guardian",)),
    ],
)
def test_fast_start_derives_an_available_guardian_id(
    repo: Path,
    home: Path,
    recording_account: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    name_input: str,
    name: str,
    guardian: str,
    taken: tuple[str, ...],
) -> None:
    monkeypatch.chdir(repo)
    for identifier in taken:
        (home / ".legion/guardians" / identifier).mkdir()
    with terminal_keys(monkeypatch, f"\x1b[B\r{name_input}\r\r\r\r") as screen:
        assert run(["--home", str(home), "--no-channel"]) == 0
    output = capsys.readouterr()
    assert output.err.splitlines() == ["starting overseer: claude-a, console only", f"session {SessionStore(home).list_sessions(pytest.fail)[0].id}"]
    assert f"Guardian id: {guardian}" in screen.getvalue()
    assert "Persona and tone (optional, you can change it later in conversation)" in screen.getvalue()
    assert (home / ".legion/guardians" / guardian / "profile.md").read_text(encoding="utf-8") == f"# {name}\n"
    assert recording_account.is_file()


@pytest.mark.integration
def test_unattended_launcher_leaves_an_unprepared_repo_untouched(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    recording_account: Path,
) -> None:
    shutil.rmtree(repo / ".legion")
    exclude = repo / ".git/info/exclude"
    before = exclude.read_bytes()
    monkeypatch.chdir(repo)
    scripted_input(monkeypatch, "", terminal=False)

    assert run(["--home", str(home), "--guardian", "fixture", "--account", "copilot-a", "--no-channel"]) == 0
    assert "starting overseer: copilot-a, console only" in capsys.readouterr().err
    assert recording_account.is_file()
    assert not (repo / ".legion").exists()
    assert saved_launch(repo, home).conversations[0].folder == repo
    assert exclude.read_bytes() == before


@pytest.mark.integration
@pytest.mark.parametrize("terminal", [False, True])
def test_cancelled_launch_leaves_home_and_folder_unchanged(
    repo: Path,
    home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    terminal: bool,
) -> None:
    stamp = home / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    if terminal:
        with terminal_keys(monkeypatch, "\x1b\r") as screen:
            assert run(["--home", str(home)]) == 0
        assert "Leave Legion?" in screen.getvalue()
    else:
        scripted_input(monkeypatch, "", terminal=False)
        assert run(["--home", str(home)]) == 1
        assert "--guardian <id> --account <id>" in capsys.readouterr().err
    assert stamp.read_text(encoding="utf-8").strip() == "0.0.1"
    assert sorted(path.name for path in (home / ".legion/guardians").iterdir()) == ["fixture"]
    assert not SessionStore(home).sessions_folder().exists()


@pytest.mark.integration
@pytest.mark.parametrize("present", [False, True])
def test_launch_ignores_a_tracked_assignment(repo: Path, home: Path, present: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    path = repo / ".legion/guardian"
    path.write_text("unknown\n", encoding="utf-8")
    git = shutil.which("git")
    assert git
    subprocess.run([git, "-C", str(repo), "add", "-f", ".legion/guardian"], check=True)
    if not present:
        path.unlink()
    calls = fake_account(monkeypatch, 0)
    with terminal_keys(monkeypatch, "\r"):
        assert run(["--home", str(home), "--repo", str(repo), "--account", "copilot-a", "--no-channel"]) == 0
    assert calls
    assert saved_launch(repo, home).guardian == "fixture"
    assert path.exists() is present
    if present:
        assert path.read_text(encoding="utf-8") == "unknown\n"


def await_guardian_launch(home: Path, launch: LaunchPlan, process: subprocess.Popen[str]) -> None:
    receipt = _launch_record.launch_path(home, launch.launch_id)
    eventually(lambda: receipt.is_file() or process.poll() is not None, f"{launch.guardian} to register or exit")
    assert receipt.is_file(), process.stderr.read() if process.poll() is not None and process.stderr else "no launch receipt"


@pytest.fixture
def waiting_account(recording_account: Path) -> Path:
    script = recording_account.parent / "bin/record.py"
    script.write_text(
        "import os, sys, time\nfrom pathlib import Path\n"
        "if sys.argv[1:2] == ['queue']: raise SystemExit(0)\n"
        f"release = Path({str(recording_account.parent)!r}) / os.environ['LEGION_LAUNCH_ID']\n"
        "while not release.exists(): time.sleep(0.05)\n",
        encoding="utf-8",
    )
    return recording_account.parent


@contextmanager
def running_guardian(repo: Path, home: Path, launch: LaunchPlan, release_folder: Path) -> Iterator[None]:
    with start_prepared(repo, home, launch) as process:
        try:
            await_guardian_launch(home, launch, process)
            yield
        finally:
            (release_folder / launch.launch_id).touch()
            _, errors = process.communicate(timeout=20)
    assert process.returncode == 0, errors


@pytest.mark.integration
def test_two_live_guardians_share_repository_operations(
    repo: Path,
    home: Path,
    waiting_account: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed_guardian(home, "second", "# Second profile\n")
    (repo / ".legion/state").mkdir()
    _repository.git(repo, "config", "user.name", "Fixture", failure="Cannot configure fixture Git identity")
    _repository.git(repo, "config", "user.email", "fixture@example.invalid", failure="Cannot configure fixture Git identity")
    _repository.git(repo, "add", ".legion", failure="Cannot stage fixture scaffold")
    _repository.git(repo, "commit", "-qm", "Fixture", failure="Cannot commit fixture scaffold")
    monkeypatch.setenv("LEGION_HOME", str(home))
    first = LaunchPlan(repo, account="codex-a", tool="codex", guardian="fixture", arguments=[])
    peer = LaunchPlan(repo, account="codex-a", tool="codex", guardian="second", arguments=[])
    threads = (THREAD, "22222222-2222-2222-2222-222222222222")
    root = str(_home.resolve_directory(repo))
    with running_guardian(repo, home, peer, waiting_account):
        with running_guardian(repo, home, first, waiting_account):
            sessions = SessionStore(home).list_sessions(pytest.fail)
            assert {session.guardian for session in sessions} == {"fixture", "second"}
            assert (
                [str(session.latest.folder) for session in sessions if session.latest]
                == [root, root]
                == {
                    "fixture": [root],
                    "second": [root],
                }
            )
            for launch, thread in zip((first, peer), threads, strict=True):
                environment = {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch.launch_id}
                instructions = mode_text(environment, {"hook_event_name": "SessionStart", "session_id": thread})
                receipt = _launch_record.read_guardian_launch(home, launch.launch_id)
                assert receipt is not None
                assert instructions.startswith(f"start overseer, session {receipt.call_id}.")
                assert SessionStore(home).read(receipt.session_id).conversations[0].thread == thread
                monkeypatch.setenv(_launch_record.LAUNCH_ID, launch.launch_id)
                monkeypatch.chdir(repo)
                assert run(["mcp", "overseer", "-p", "session", receipt.call_id]) == 0
                context = capsys.readouterr().out
                assert context.startswith(f"Session `{receipt.call_id}`. You are Guardian {launch.guardian}.")
                assert f"You are Guardian {launch.guardian};" in context
                assert ("# Second profile" in context) == (launch == peer)
                assert run(["mcp", "context", "-p", "path", str(repo)]) == 0
                capsys.readouterr()

            monkeypatch.setenv(_launch_record.LAUNCH_ID, first.launch_id)
            assert run(["--home", str(home), "mcp", "inbox_write", "-p", "action", "send", "-p", "guardian", "second", "-p", "text", "for the peer"]) == 0
            assert not _inbox.has_pending("fixture", home)
            assert _inbox.has_pending("second", home)
            item = write_strategy(repo, "backlog", "add", {"title": "Idea", "origin": "owner", "reason": "Later"}, intent="Record the idea", tags={}, home=home, caller=fixture_caller(home))
            entry = cast(dict[str, object], item["item"])
            seen = backlog_list(repo).tags
            write_strategy(repo, "backlog", "set", {**entry, "reason": "First edit"}, tags=seen, home=home, caller=fixture_caller(home))
            assert dispatch_fakes.reserve(home, "prior-run", repo=repo, account="removed-account", tool="codex", launch_id=first.launch_id)
            _journal.fail_unclaimed(home, "prior-run", "fixture failed before starting")

            monkeypatch.setenv(_launch_record.LAUNCH_ID, peer.launch_id)
            capsys.readouterr()
            assert run(["mcp", "inbox"]) == 0
            [message] = json.loads(capsys.readouterr().out)["data"]["messages"]
            assert (message["from"], message["text"]) == ("Guardian fixture", "for the peer")
            with pytest.raises(StrategyError, match="changed since you read it"):
                write_strategy(repo, "backlog", "set", {**entry, "reason": "Stale edit"}, tags=seen, home=home, caller=fixture_caller(home))
            assert _admit.close_dispatch(Stores(home), "prior-run", fixture_caller(home)).splitlines()[0] == "closed: dispatch prior-run"
        sessions = SessionStore(home).list_sessions(pytest.fail)
        assert {session.guardian for session in sessions} == {"fixture", "second"}
        assert (
            [str(session.latest.folder) for session in sessions if session.latest]
            == [root, root]
            == {
                "fixture": [root],
                "second": [root],
            }
        )
        assert _repository.require_guardian(repo, Stores(home), fixture_caller(home)).guardian == "second"


@pytest.fixture
def live_codex(repo: Path, home: Path, recording_account: Path) -> Iterator[tuple[LaunchPlan, Path]]:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    (folder / "access.json").write_text('{"dmPolicy":"allowlist","allowFrom":["123"],"groups":{}}', encoding="utf-8")
    release = recording_account.with_name("release")
    started = recording_account.with_name("started")
    recorded = recording_account.with_suffix(".tmp")
    queued = recording_account.with_name("queued.json")
    script = recording_account.parent / "bin/record.py"
    script.write_text(
        "import json, os, sys, time\nfrom pathlib import Path\n"
        "if sys.argv[1:2] == ['queue']:\n"
        f"    with Path({str(queued)!r}).open('a', encoding='utf-8') as stream:\n"
        "        stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "    raise SystemExit(0)\n"
        + script.read_text(encoding="utf-8").replace(repr(str(recording_account)), repr(str(recorded)))
        + f"Path({str(recorded)!r}).replace({str(recording_account)!r})\nPath({str(started)!r}).touch()\n"
        f"release = Path({str(release)!r})\n"
        "own_release = release.with_name(os.environ['LEGION_LAUNCH_ID'])\n"
        "while not release.exists() and not own_release.exists(): time.sleep(0.05)\n",
        encoding="utf-8",
    )
    launch = LaunchPlan(repo, account="codex-a", tool="codex", arguments=[], guardian="fixture", channels={"telegram": "main"})
    # The launcher installs POSIX signal handlers on its main thread. The tests drive the listener themselves.
    launcher = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from legion.services.launch import _start\n"
        "from legion.services.channels import _receivers, _telegram\n"
        "from legion.services.stores import Stores\n"
        "_telegram.call_bot = lambda _token, method, *_args: [] if method == 'getMyCommands' else True\n"
        "_receivers.start_listener = lambda *_args: None\n"
        "from legion.services.launch._plan import LaunchPlan\n"
        "values = json.loads(sys.argv[2])\n"
        "values['folder'] = Path(values['folder'])\n"
        "launch = LaunchPlan(**values)\n"
        "home = Path(sys.argv[3])\n"
        "raise SystemExit(_start.start_launch(launch, stores=Stores(home)))\n"
    )
    with subprocess.Popen([sys.executable, "-c", launcher, str(repo), launch_payload(launch), str(home)], cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as running:
        try:
            eventually(lambda: started.exists() or running.poll() is not None, "fixture Codex to start or exit")
            assert running.poll() is None, "fixture Codex exited before registration"
            subprocess.run(
                [sys.executable, str(_validate.PLUGIN_ROOT / "hooks/session_start.py")],
                input=json.dumps({"cwd": str(repo), "hook_event_name": "SessionStart", "session_id": THREAD}),
                text=True,
                env={**os.environ, "LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch.launch_id},
                check=True,
                capture_output=True,
            )
            yield launch, queued
        finally:
            release.touch()
            try:
                output, errors = running.communicate(timeout=20)
            except subprocess.TimeoutExpired:
                running.kill()
                raise
            assert running.returncode == 0, output + errors


def deliver_owner_messages(repo: Path, home: Path, launch_id: str, *updates: int) -> int:
    def poll_once(_token: str, _method: str, fields: dict[str, str], _files: object) -> JsonValue:
        if "offset" in fields:
            raise KeyboardInterrupt
        return [{"update_id": number, "message": {"message_id": number, "chat": {"id": 123, "type": "private"}, "from": {"id": 123}, "text": "hello"}} for number in updates]

    return _listener.run("main", repo, launch_id, home=home, post=poll_once)


@pytest.mark.integration
def test_running_session_reopens_the_same_conversation_without_its_channel(
    repo: Path, home: Path, live_codex: tuple[LaunchPlan, Path], recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _launch_record.read_guardian_launch(home, live_codex[0].launch_id)
    assert first is not None
    codex_transcript(home, THREAD)
    recording_account.unlink()
    receiver = home / ".legion/channels/telegram/main/listener.pid"
    receiver.write_text(str(os.getpid()), encoding="utf-8")
    command = [sys.executable, "-m", "legion.cli", "--home", str(home), "--session", first.session_id]
    with subprocess.Popen(command, cwd=repo.parent, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
        second = None
        try:
            eventually(lambda: recording_account.exists() or process.poll() is not None, "second window to start or exit")
            assert process.poll() is None, process.stderr.read() if process.stderr else ""
            recorded = json.loads(recording_account.read_bytes())
            second = _launch_record.read_guardian_launch(home, recorded["receipt"]["launchId"])
            assert second is not None
            assert (second.session_id, second.repo, second.channel) == (first.session_id, first.repo, "")
            assert first.channel == "main"
            words = recorded["argv"]
            assert words[words.index("resume") + 1] == THREAD
            assert first.call_id != second.call_id
            place = find_place(repo, home)
            monkeypatch.chdir(repo)
            for receipt in (first, second):
                environment = {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: receipt.launch_id}
                event = {"hook_event_name": "SessionStart", "source": "startup" if receipt == first else "resume", "session_id": THREAD}
                assert receipt.call_id in mode_text(environment, event)
                monkeypatch.setenv(_launch_record.LAUNCH_ID, receipt.launch_id)
                assert run(["--home", str(home), "mcp", "overseer", "-p", "session", receipt.call_id]) == 0
                assert receipt.call_id in capsys.readouterr().out
                assert run(["--home", str(home), "mcp", "context", "-p", "path", str(repo)]) == 0
                capsys.readouterr()
            assert SessionStore(home).read(first.session_id).conversations[0].thread == THREAD
            assert required_reads(Stores(home), first, [place]) == required_reads(Stores(home), second, [place]) == []
            changed = "22222222-2222-2222-2222-222222222222"
            event = {"hook_event_name": "SessionStart", "source": "clear", "session_id": changed}
            assert first.call_id in mode_text({"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: first.launch_id}, event)
            assert second.call_id in mode_text(environment, event | {"source": "compact", "session_id": THREAD})
            assert SessionStore(home).read(first.session_id).conversations[0].thread == changed
            receiver.unlink()
            assert deliver_owner_messages(repo, home, first.launch_id, 1) == _receivers.STOPPED
            _inbox.send("fixture", "repo-a", "hello", SessionStore(home))
            assert [json.loads(line)[2] for line in live_codex[1].read_text(encoding="utf-8").splitlines()] == [changed, changed]
            assert len(SessionStore(home).list_sessions(pytest.fail)) == 1
        finally:
            if second is not None:
                (recording_account.parent / second.launch_id).touch()
            elif process.poll() is None:
                recording_account.with_name("release").touch()
            output, errors = process.communicate(timeout=20)
    assert process.returncode == 0, output + errors
    assert "resuming overseer: codex-a, console only" in errors
    still_open = _launch_record.read_guardian_launch(home, first.launch_id)
    assert still_open is not None
    assert still_open.channel == "main"


@pytest.mark.integration
def test_real_registration_reaches_status_listener_and_queues(repo: Path, home: Path, live_codex: tuple[LaunchPlan, Path]) -> None:
    launch, queued = live_codex
    alias = repo / ".." / repo.name

    [session] = SessionStore(home).list_sessions(pytest.fail)
    assert [channel.id for channel in _settings_io.load(home).channels] == ["main"]
    listener = deliver_owner_messages(alias, home, launch.launch_id, 1, 2)
    [owner_pointer] = queued.read_text(encoding="utf-8").splitlines()
    assert json.loads(owner_pointer) == ["queue", "--thread", THREAD, "--message", "New owner message on channel main; read it with the channel tool."]
    assert len(list((_home.message_folder(home, "fixture", "main") / "new").glob("*.json"))) == 2
    assert not _inbox.has_pending("fixture", home)
    _inbox.send("fixture", "repo-a", "hello", SessionStore(home))
    [_, guardian_pointer] = queued.read_text(encoding="utf-8").splitlines()
    nudge = json.loads(guardian_pointer)

    assert session.latest is not None
    assert (str(session.latest.folder), listener, nudge) == (
        str(_home.resolve_directory(repo)),
        _receivers.STOPPED,
        ["queue", "--thread", THREAD, "--message", "New Guardian message from repo-a; read it with the inbox tool."],
    )


@pytest.mark.integration
def test_new_session_beside_a_live_session_leaves_its_channel_and_wakes_the_newest(
    repo: Path,
    home: Path,
    live_codex: tuple[LaunchPlan, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first, queued = live_codex
    original = _launch_record.read_guardian_launch(home, first.launch_id)
    assert original is not None
    receiver = home / ".legion/channels/telegram/main/listener.pid"
    receiver.write_text(str(os.getpid()), encoding="utf-8")
    monkeypatch.chdir(repo)
    older_thread = "22222222-2222-2222-2222-222222222222"
    older = seed_session(home, repo, "codex-a", older_thread)
    past = datetime(2025, 1, 1, tzinfo=UTC)
    os.utime(SessionStore(home).sessions_folder() / older.id / "conversations" / f"{older.conversations[0].id}.json", (past.timestamp(), past.timestamp()))
    codex_transcript(home, older_thread)

    def console_only(_agent: Agent, arguments: list[str], _home_dir: Path, **options: Any) -> int:
        assert "resume" not in arguments
        assert options["channels"] == {}
        options["before_start"]({_launch_record.LAUNCH_ID: options["launch_id"]})
        receipt = _launch_record.read_guardian_launch(home, options["launch_id"])
        assert receipt is not None
        assert receipt.session_id not in (original.session_id, older.id)

        receiver.unlink()
        assert deliver_owner_messages(repo, home, first.launch_id, 1) == _receivers.STOPPED
        _inbox.send("fixture", "repo-a", "message before the newest has a thread", SessionStore(home))
        mode_text({"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: receipt.launch_id}, {"hook_event_name": "SessionStart", "session_id": "newest-thread"})
        assert deliver_owner_messages(repo, home, first.launch_id, 2) == _receivers.STOPPED
        assert len(list((_home.message_folder(home, "fixture", "main") / "new").glob("*.json"))) == 2
        owner_before_thread, waiting, owner_after_thread = map(json.loads, queued.read_text(encoding="utf-8").splitlines())
        assert waiting[:3] == ["queue", "--thread", THREAD]
        assert owner_before_thread == owner_after_thread == ["queue", "--thread", THREAD, "--message", "New owner message on channel main; read it with the channel tool."]

        output = capsys.readouterr()
        assert f"channel main is busy; starting without it. {receiver} names live process {os.getpid()}. Close that receiver, or delete the file if none runs." in output.err.splitlines()
        assert "starting overseer: codex-a, console only" in output.err.splitlines()
        sessions = SessionStore(home).list_sessions(pytest.fail)
        assert [row.id for row in sessions] == [receipt.session_id, original.session_id, older.id]
        assert all(row.guardian == "fixture" for row in sessions)
        earlier = datetime.now(UTC).timestamp() - 60
        os.utime(SessionStore(home).sessions_folder() / receipt.session_id / "conversations" / f"{receipt.conversation_id}.json", (earlier, earlier))
        _inbox.send("fixture", "repo-a", "message for older launch with newer activity", SessionStore(home))
        assert json.loads(queued.read_text(encoding="utf-8").splitlines()[-1])[:3] == ["queue", "--thread", THREAD]
        GuardianCaller(SessionStore(home), {}).find(launch_id=receipt.launch_id)
        _inbox.send("fixture", "repo-a", "message for the newest", SessionStore(home))
        pointer = queued.read_text(encoding="utf-8").splitlines()[-1]
        assert json.loads(pointer)[0:3] == ["queue", "--thread", "newest-thread"]
        return 0

    monkeypatch.setattr(_start, "run_account", console_only)
    receiver.write_text(str(os.getpid()), encoding="utf-8")
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "codex-a", "--channel", "main"]) == 1
    assert f"{receiver} names live process {os.getpid()}. Close that receiver, or delete the file if none runs." in capsys.readouterr().err
    assert run(["--home", str(home), "--guardian", "fixture", "--account", "codex-a"]) == 0
    assert [channel.id for channel in _settings_io.load(home).channels] == ["main"]
    _inbox.send("fixture", "repo-a", "message after closing", SessionStore(home))
    assert json.loads(queued.read_text(encoding="utf-8").splitlines()[-1])[0:3] == ["queue", "--thread", THREAD]
    assert _channel.remove(SessionStore(home), "main") == (
        f"removed: channel main from session {original.session_id} (active just now). Unread messages stay saved; add the channel again for fixture to read them."
    )
    assert not _settings_io.load(home).channels

    # The removed binding's listener has stopped, while the old tool is still registered.
    seed_guardian(home, "another", "# Another Guardian\n")
    assert _channel.add(GuardianStore(home), "main", "telegram", "123", "another") == "added: channel main"

    def connected(_agent: Agent, _arguments: list[str], _home_dir: Path, **options: Any) -> int:
        assert options["channels"] == {"telegram": receiver.parent}
        assert len(list((_home.message_folder(home, "fixture", "main") / "new").glob("*.json"))) == 2
        return 0

    monkeypatch.setattr(_start, "run_account", connected)
    next_launch = LaunchPlan(repo, account="codex-a", tool="codex", arguments=[], guardian="another", channels={"telegram": "main"}, required_channels=("main",))
    assert _start.start_launch(next_launch, stores=Stores(home)) == 0


@pytest.mark.integration
def test_channel_and_inbox_work_after_dismiss(repo: Path, home: Path, live_codex: tuple[LaunchPlan, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    launch, _ = live_codex
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "dismiss", "--yes"]) == 0
    capsys.readouterr()

    assert deliver_owner_messages(repo, home, launch.launch_id, 1) == _receivers.STOPPED
    _inbox.send("fixture", "repo-a", "A Guardian letter after dismiss", SessionStore(home))
    monkeypatch.setenv(_launch_record.LAUNCH_ID, launch.launch_id)
    for tool, text in (("channel", "hello"), ("inbox", "A Guardian letter after dismiss")):
        assert run(["--home", str(home), "mcp", tool]) == 0
        assert text in capsys.readouterr().out
    assert not (repo / ".legion").exists()


@pytest.mark.integration
def test_guardian_letter_skips_a_newer_session_without_wake_support(repo: Path, home: Path, live_codex: tuple[LaunchPlan, Path], monkeypatch: pytest.MonkeyPatch) -> None:
    first, queued = live_codex

    def console_only(_agent: Agent, _arguments: list[str], _home_dir: Path, **options: Any) -> int:
        options["before_start"]({_launch_record.LAUNCH_ID: options["launch_id"]})
        receipt = _launch_record.read_guardian_launch(home, options["launch_id"])
        assert receipt is not None
        mode_text({"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: receipt.launch_id}, {"hook_event_name": "SessionStart", "session_id": "newer-claude-thread"})
        assert deliver_owner_messages(repo, home, first.launch_id, 1) == _receivers.STOPPED
        _inbox.send("fixture", "repo-a", "hello", SessionStore(home))
        return 0

    monkeypatch.setattr(_start, "run_account", console_only)
    with terminal_keys(monkeypatch, "\r"):
        assert run(["--home", str(home), "--repo", str(repo), "--tool", "claude", "--no-channel"]) == 0
    owner, letter = map(json.loads, queued.read_text(encoding="utf-8").splitlines())
    assert owner == ["queue", "--thread", THREAD, "--message", "New owner message on channel main; read it with the channel tool."]
    assert letter == ["queue", "--thread", THREAD, "--message", "New Guardian message from repo-a; read it with the inbox tool."]


@pytest.mark.integration
def test_listener_rejects_wrong_repo_and_stale_receipt(repo: Path, home: Path, live_codex: tuple[LaunchPlan, Path], tmp_path: Path) -> None:
    launch, queued = live_codex
    other = tmp_path / "other"
    other.mkdir()

    def unexpected_poll(*_args: object) -> JsonValue:
        pytest.fail("listener polled without a matching repository and receipt")

    receipt = _launch_record.launch_path(home, launch.launch_id)
    published = json.loads(receipt.read_text(encoding="utf-8"))
    receipt.write_text(json.dumps(published | {"repo": str(other)}), encoding="utf-8")
    assert _listener.run("main", other, launch.launch_id, home=home, post=unexpected_poll) == _receivers.REFUSED
    receipt.write_text(json.dumps(published | {"launchId": "a" * 32}), encoding="utf-8")
    assert _listener.run("main", repo, launch.launch_id, home=home, post=unexpected_poll) == _receivers.REFUSED
    _inbox.send("fixture", "repo-a", "hello", SessionStore(home))
    assert not queued.exists()


@pytest.mark.integration
def test_one_guardian_runs_in_two_repositories_and_closes_independently(repo: Path, home: Path, waiting_account: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    shutil.copytree(repo, other)
    first = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=[], guardian="fixture")
    second = LaunchPlan(other, account="copilot-a", tool="copilot", arguments=[], guardian="fixture")
    with running_guardian(repo, home, first, waiting_account):
        sessions = SessionStore(home).list_sessions(pytest.fail)
        [original] = sessions
        with running_guardian(other, home, second, waiting_account):
            sessions = SessionStore(home).list_sessions(pytest.fail)
            newer, older = sessions
            assert older == original
            assert newer.latest is not None
            assert newer.latest.folder == _home.resolve_directory(other)
            assert newer.id != original.id
        sessions = SessionStore(home).list_sessions(pytest.fail)
        assert [session.id for session in sessions] == [newer.id, original.id]
    sessions = SessionStore(home).list_sessions(pytest.fail)
    assert [session.id for session in sessions] == [newer.id, original.id]


@pytest.mark.integration
def test_simultaneous_creations_of_one_guardian_leave_one_folder(repo: Path, tmp_path: Path) -> None:
    other_repo = tmp_path / "other"
    shutil.copytree(repo, other_repo)
    home = tmp_path / "launch-home"
    use_python_account(home)
    release = tmp_path / "release"
    arguments = ["-c", "import time; from pathlib import Path\n" + f"while not Path({str(release)!r}).exists(): time.sleep(0.05)"]
    first_launch = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=arguments, guardian="shared", profile="# First\n", identity=Guardian("shared", "First", ["developer"]))
    second_launch = LaunchPlan(other_repo, account="copilot-a", tool="copilot", arguments=arguments, guardian="shared", profile="# Second\n", identity=Guardian("shared", "Second", ["developer"]))
    with start_prepared(repo, home, first_launch) as first, start_prepared(other_repo, home, second_launch) as second:
        try:
            eventually(lambda: first.poll() is not None or second.poll() is not None, "losing tool to exit")
            loser, winner = (first, second) if first.poll() is not None else (second, first)
            output, errors = loser.communicate(timeout=1)
            assert (loser.returncode, output) == (1, "")
            assert errors.strip() == "shared already exists; run legion again"
        finally:
            release.touch()
            first.communicate(timeout=20)
            second.communicate(timeout=20)
    assert winner.returncode == 0
    profile = GuardianStore(home).guardian_profile("shared")
    folder = profile.parent
    assert list(folder.parent.iterdir()) == [folder]
    assert {entry.name for entry in folder.iterdir()} == {"profile.md", "guardian.json", "notes.md"}
    assert profile.read_text(encoding="utf-8") == ("# First\n" if winner is first else "# Second\n")


@pytest.mark.integration
def test_parallel_starts_share_only_one_listener(repo: Path, home: Path) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    (folder / "access.json").write_text('{"allowFrom":["123"]}', encoding="utf-8")
    worker = """
import json
import sys
from pathlib import Path
from legion.core._launch_record import LAUNCH_ID
from legion.services.launch import _start
from legion.services.channels import _listener, _receivers, _telegram
from legion.services.stores import Stores

repo = Path(sys.argv[1])
from legion.services.launch._plan import LaunchPlan
values = json.loads(sys.argv[2])
values['folder'] = Path(values['folder'])
launch = LaunchPlan(**values)
home = Path(sys.argv[3])
ready = home / launch.launch_id

def poll(*args):
    sys.stdin.read(1)
    raise KeyboardInterrupt

def account(*args, **options):
    options["before_start"]({LAUNCH_ID: launch.launch_id})
    options["after_start"]()
    ready.touch()
    sys.stdin.read(1)
    return _listener.run("main", repo, launch.launch_id, home=home, post=poll)

_telegram.call_bot = lambda _token, method, *_args: [] if method == "getMyCommands" else True
_receivers.start_listener = lambda *args: None
_start.run_account = account
raise SystemExit(_start.start_launch(launch, stores=Stores(home)))
"""
    launches = [LaunchPlan(repo, account="codex-a", tool="codex", arguments=[], guardian="fixture", channels={"telegram": "main"}) for _ in range(2)]
    commands = [[sys.executable, "-c", worker, str(repo), launch_payload(launch), str(home)] for launch in launches]
    with (
        subprocess.Popen(commands[0], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as first,
        subprocess.Popen(commands[1], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as second,
    ):
        try:
            eventually(lambda: all((home / launch.launch_id).exists() for launch in launches), "both launch receipts")
            assert first.stdin is not None
            first.stdin.write("x")
            first.stdin.flush()
            pid_file = folder / "listener.pid"

            def read_claim() -> bytes:
                try:
                    return pid_file.read_bytes()
                except (FileNotFoundError, PermissionError):
                    return b""

            claimed = eventually(read_claim, "first listener claim")
            _, errors = second.communicate(input="x", timeout=15)
            assert second.returncode == _receivers.CONFLICT, errors
            assert "another receiver is polling this channel" in errors
            assert pid_file.read_bytes() == claimed
        finally:
            if second.poll() is None:
                second.communicate(timeout=15)
            _, errors = first.communicate(input="x", timeout=15)
    assert first.returncode == 0, errors
    assert not pid_file.exists()
    assert len(SessionStore(home).list_sessions(pytest.fail)) == 2


def test_start_drops_unstarted_session_when_guardian_is_deleted(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=[], guardian="fixture")
    sync = os.fsync

    def delete_while_staging(fd: int) -> None:
        sync(fd)
        monkeypatch.setattr(os, "fsync", sync)
        stores = Stores(home)
        assert delete_guardian(stores, "fixture") == "deleted: Guardian fixture"

    monkeypatch.setattr(os, "fsync", delete_while_staging)
    calls = fake_account(monkeypatch, 0)
    with pytest.raises(OverseerError, match="Guardian fixture does not exist"):
        _start.start_launch(launch, stores=Stores(home))
    assert not calls
    assert not SessionStore(home).list_sessions(pytest.fail)
    assert not _launch_record.launch_path(home, launch.launch_id).exists()


def test_start_can_see_a_new_guardian_after_its_details_are_ready(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    creator = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=[], guardian="new", profile="# New", identity=Guardian("new", "New", ["developer"]))
    peer = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=[], guardian="new")
    sync = os.fsync

    def start_while_staging(fd: int) -> None:
        sync(fd)
        monkeypatch.setattr(os, "fsync", sync)
        with pytest.raises(OverseerError, match="Guardian new does not exist"):
            _start.start_launch(peer, stores=Stores(home))

    monkeypatch.setattr(os, "fsync", start_while_staging)
    calls = fake_account(monkeypatch, 0)
    assert _start.start_launch(creator, stores=Stores(home)) == 0
    assert _start.start_launch(peer, stores=Stores(home)) == 0
    assert len(calls) == 2


@pytest.mark.integration
def test_start_discards_a_crashed_launch_note(repo: Path, home: Path) -> None:
    use_python_account(home)
    with subprocess.Popen([sys.executable, "-c", "pass"]) as ended:
        assert ended.wait(timeout=20) == 0
    identifier = "a" * 32
    write_guardian_registration(home, repo, pid=ended.pid, tool="copilot", account="copilot-a", launch_id=identifier, guardian="fixture")
    note = _launch_record.launch_path(home, identifier)
    publish_launch(home, _launch_record.GuardianLaunch("copilot", "copilot-a", note.stem, guardian="fixture", repo=repo, channel=""))
    launch = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=["-c", "pass"], guardian="fixture")
    assert _start.start_launch(launch, stores=Stores(home)) == 0
    assert not note.exists()


@pytest.mark.integration
@pytest.mark.parametrize("words", [[], ["--no-channel"]])
def test_public_routes_use_python(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, words: list[str]) -> None:
    monkeypatch.chdir(repo)
    keys = "\r\x1b[B\r" if words else "\r\r\x1b[B\r"
    with terminal_keys(monkeypatch, keys) as screen:
        assert run(["--home", str(home), *words]) == 0
    assert "Which account should fixture use?" in screen.getvalue()
    assert len(launched) == 1
    assert launched[0][1].account == "codex-a"


@pytest.mark.parametrize("words", [["--unknown"], ["--dry-run"], ["--session", "1234", "--guardian", "fixture"]])
def test_public_usage_errors_never_launch(home: Path, launched: list, words: list[str]) -> None:
    assert run(["--home", str(home), *words]) == 2
    assert not launched


@pytest.mark.integration
def test_public_explicit_options_and_literal_arguments(home: Path, repo: Path, launched: list) -> None:
    literals = ["--model", "two words", "", "semi;literal", "quote'value", "< > | & ^ %"]
    words = ["--guardian", "fixture", "--account", "copilot-a", "--tool", "copilot", "--repo", str(repo), "--no-channel", *[f"--argument={value}" for value in literals]]
    assert run(["--home", str(home), *words]) == 0
    assert launched[0][1].arguments[0].startswith("--session-id=")
    assert launched[0][1].arguments[1:] == ["--name=fixture · my project", *literals]


@pytest.mark.parametrize("start_at_home", [False, True])
def test_launch_and_continue_without_a_repository(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], start_at_home: bool) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    folder = home if start_at_home else tmp_path / "empty"
    folder.mkdir(exist_ok=True)
    seed_guardian(home, "fixture", "# Fixture\n")
    calls = fake_account(monkeypatch, 0)
    options = ["--home", str(home), "--no-channel"]
    before = sorted(folder.iterdir())

    assert run([*options, "--repo", str(folder), "--guardian", "fixture", "--account", "codex-a"]) == 0
    session = saved_launch(folder, home)
    assert run([*options, "--session", session.id]) == 0

    assert [call[3] for call in calls] == [folder, folder]
    assert sorted(folder.iterdir()) == before
    output = capsys.readouterr()
    assert "starting overseer: codex-a, console only" in output.err
    assert "Set it up" not in output.out + output.err


@pytest.mark.integration
@pytest.mark.parametrize("linked", [False, True])
def test_launch_and_continue_from_a_repository_subfolder(home: Path, tmp_path: Path, initialized_repo: Path, monkeypatch: pytest.MonkeyPatch, linked: bool) -> None:
    seed_guardian(home, "fixture", "# Fixture\n")
    checkout = initialized_repo
    git = shutil.which("git")
    assert git is not None
    if linked:
        checkout = tmp_path / "linked"
        subprocess.run([git, "-C", str(initialized_repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "--allow-empty", "-qm", "Base"], check=True)
        subprocess.run([git, "-C", str(initialized_repo), "worktree", "add", "--quiet", "--detach", str(checkout)], check=True)
    folder = checkout / "subfolder"
    folder.mkdir()
    calls = fake_account(monkeypatch, 0)

    assert run(["--home", str(home), "--no-channel", "--repo", str(folder), "--guardian", "fixture", "--account", "codex-a"]) == 0
    session = saved_launch(folder, home)
    assert run(["--home", str(home), "--no-channel", "--session", session.id]) == 0

    assert [call[3] for call in calls] == [folder, folder]
    assert list(folder.iterdir()) == []
    assert not (checkout / ".legion").exists()


@pytest.mark.integration
def test_channel_refusal_leaves_repository_unconfigured(unconfigured_repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    scripted_input(monkeypatch, "", terminal=False)

    code = run(["--home", str(home), "--repo", str(unconfigured_repo), "--guardian", "fixture", "--account", "claude-a", "--channel", "main"])
    error = capsys.readouterr().err
    assert code == 1
    assert ".env is missing" in error
    assert not (unconfigured_repo / ".legion/configuration/project.json").exists()
    assert not (unconfigured_repo / ".legion/state").exists()
    assert not recording_account.exists()


@pytest.mark.integration
def test_validation_refuses_before_history_or_launch(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    path = _home.settings_path(home)
    path.write_text('{"schemaVersion":99}', encoding="utf-8")
    with terminal_keys(monkeypatch):
        assert run(["--home", str(home), "--repo", str(repo)]) == 1
    assert "schemaVersion" in capsys.readouterr().err
    assert not SessionStore(home).sessions_folder().exists()
    assert not launched


@pytest.mark.integration
def test_launch_and_continue_with_an_invalid_project_file(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = repo / ".legion/configuration/project.json"
    project.write_text('{"schemaVersion":99}', encoding="utf-8")
    calls = fake_account(monkeypatch, 0)

    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "codex-a", "--no-channel"]) == 0
    session = saved_launch(repo, home)
    assert run(["--home", str(home), "--session", session.id, "--no-channel"]) == 0
    assert [call[3] for call in calls] == [repo, repo]
    assert project.read_text(encoding="utf-8") == '{"schemaVersion":99}'


@pytest.mark.parametrize(("tool", "channels", "expected"), [("copilot", (), "copilot-a"), ("claude", ("main",), "claude-a")])
def test_account_eligibility(home: Path, repo: Path, tool: str, channels: tuple[str, ...], expected: str) -> None:
    launch = prepare_launch(LaunchRequest(repo, tool=tool, channels=channels), GuardianChoice("fixture", "explicit"), Stores(home), _settings_io.load(home))
    assert launch.account == expected


@pytest.mark.integration
def test_new_session_marks_the_most_recent_account(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_session(home, repo, "codex-a")
    with terminal_keys(monkeypatch, "\r\r") as screen:
        assert run(["--home", str(home), "--repo", str(repo)]) == 0
    assert "❯ codex-a (codex) (last)" in screen.getvalue()
    assert launched[0][1].account == "codex-a"


def test_remote_accounts_never_lead(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    saved = json.loads(_home.settings_path(home).read_text(encoding="utf-8"))
    saved["workers"] = [{"id": "build-box", "identity": "5b1e" * 8}]
    saved["agents"] = [agent for agent in saved["agents"] if agent["tool"] == "claude"] + [{"id": "claude-remote", "tool": "claude", "worker": "build-box"}]
    save_settings(home, PersonalisationSettings.model_validate(saved))
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "claude-remote"]) == 1
    assert capsys.readouterr().err.strip() == "Error: account claude-remote runs on worker build-box; only accounts on this machine lead or run directly."
    assert not launched
    with terminal_keys(monkeypatch, "\r"):
        assert run(["--home", str(home), "--repo", str(repo), "--tool", "claude"]) == 0
    assert launched[0][1].account == "claude-a"


@pytest.mark.integration
@pytest.mark.parametrize(
    ("options", "foreign", "error"),
    [
        (["--account", "absent"], False, "unknown account 'absent'"),
        (["--account", "claude-a", "--tool", "codex"], False, "account 'claude-a' is a claude account, not codex"),
        (["--account", "claude-a", "--channel", "absent"], False, "unknown channel 'absent'"),
        (["--account", "claude-a", "--channel", "main"], True, "channel 'main' belongs to Guardian other"),
        (["--account", "copilot-a", "--channel", "main"], False, "channel 'main' does not support tool 'copilot'"),
    ],
)
def test_explicit_invalid_account_or_channel_refuses_before_launch(home: Path, repo: Path, capsys: pytest.CaptureFixture[str], options: list[str], foreign: bool, error: str) -> None:
    if foreign:
        path = _home.settings_path(home)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["channels"][0]["guardian"] = "other"
        path.write_text(json.dumps(data), encoding="utf-8")
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", *options]) == 1
    assert capsys.readouterr().err.splitlines()[-1] == f"Error: {error}"
    assert not SessionStore(home).sessions_folder().exists()


def write_saved_launch(repo: Path, home: Path, *, account: str = "claude-a") -> Session:
    session = seed_session(home, repo, account, THREAD)
    if account == "codex-a":
        codex_transcript(home, THREAD)
    if account == "claude-a":
        project = home / "claude/projects/fixture"
        project.mkdir(parents=True)
        (project / f"{THREAD}.jsonl").touch()
    return session


@pytest.mark.integration
def test_saved_launch_replays_its_channel(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_saved_launch(repo, home)
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    calls = fake_account(monkeypatch, 0)
    monkeypatch.chdir(repo.parent)
    with terminal_keys(monkeypatch, "\x1b[B\r"):
        assert run(["--home", str(home)]) == 0
    assert calls[0][3] == repo
    assert calls[0][1] == ["--resume", THREAD, "--name", "fixture · my project", "--channels", "plugin:telegram@claude-plugins-official", "--", "start overseer"]
    assert calls[0][5] == {"telegram": folder}


@pytest.mark.parametrize("scenario", ["connected", "failed-menu", "console", "pairing"])
def test_guardian_launch_checks_the_connected_telegram_menu(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scenario: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    (folder / "access.json").write_text('{"allowFrom":["123"]}', encoding="utf-8")
    if scenario == "pairing":
        settings = _settings_io.load(home)
        save_settings(home, settings.model_copy(update={"channels": []}))
    connected = scenario in ("connected", "failed-menu")
    launch = LaunchPlan(
        repo,
        account="claude-a",
        tool="claude",
        guardian="fixture",
        arguments=[],
        channels={"telegram": "main"} if connected else {},
        pairing=_launch_record.Pairing("telegram", "main") if scenario == "pairing" else None,
    )
    menus: dict[str, JsonValue] = {}
    events: list[str] = []

    def bot(key: str, method: str, fields: dict[str, str], files: list[tuple[str, Path]]) -> JsonValue:
        assert connected
        assert key == "123:fixture"
        assert files == []
        events.append(method)
        if scenario == "failed-menu":
            raise _telegram.TelegramError("fixture offline")
        scope = fields["scope"]
        if method == "getMyCommands":
            return menus.get(scope, [])
        assert method == "setMyCommands"
        menus[scope] = json.loads(fields["commands"])
        return True

    def account(*_args: object, before_start: Callable[[dict[str, str]], None], launch_id: str, after_start: Callable[[], None], **_kwargs: object) -> int:
        environment = {"LEGION_HOME": str(home), "LEGION_LAUNCH_ID": launch_id}
        before_start(environment)
        if scenario == "pairing":
            instructions = mode_text(environment)
            assert "start overseer" not in instructions
            assert "Pairing channel main. Use legion-telegram to finish pairing." in instructions.splitlines()
        after_start()
        events.append("started account")
        return 0

    monkeypatch.setattr(_telegram, "call_bot", bot)
    monkeypatch.setattr(_start, "run_account", account)
    if scenario == "pairing":
        write_saved_launch(repo, home, account="codex-a")
        previous = saved_launch(repo, home)
        with terminal_keys(monkeypatch, "\r"):
            assert run(["--home", str(home), "--repo", str(repo), "--pair", "main"]) == 0
        assert saved_launch(repo, home) == previous
    else:
        assert _start.start_launch(launch, stores=Stores(home)) == 0
    output = capsys.readouterr()
    start_line = "starting overseer: claude-a, channel main"
    result_line = f"launched claude-a (claude) in {repo}, channel main"
    if scenario == "connected":
        assert events == ["getMyCommands", "setMyCommands", "getMyCommands", "setMyCommands", "started account"]
        assert list(menus) == ['{"type": "default"}', '{"type": "chat", "chat_id": 123}']
        assert output.out.splitlines() == ["set: telegram menu", result_line]
        session = saved_launch(repo, home)
        assert output.err.splitlines() == [start_line, f"session {session.id}", "checking: telegram menu"]
        events.clear()

        resumed = replace(launch, session_id=session.id, conversation_id=session.conversations[0].id)
        assert _start.start_launch(resumed, stores=Stores(home)) == 0
        output = capsys.readouterr()
        assert events == ["getMyCommands", "getMyCommands", "started account"]
        assert output.out.splitlines() == ["skip: telegram menu (already done)", result_line]
        assert output.err.splitlines() == [start_line.replace("starting", "resuming"), f"session {session.id}", "checking: telegram menu"]
    elif scenario == "failed-menu":
        assert events == ["getMyCommands", "started account"]
        assert output.out.splitlines() == [result_line]
        assert output.err.splitlines() == [
            start_line,
            f"session {saved_launch(repo, home).id}",
            "checking: telegram menu",
            "warning: Telegram menu for channel main: getMyCommands failed (network error)",
        ]
    elif scenario == "console":
        assert events == ["started account"]
        assert output.out.splitlines() == [f"launched claude-a (claude) in {repo}, console only"]
        assert output.err.splitlines() == ["starting overseer: claude-a, console only", f"session {saved_launch(repo, home).id}"]
    else:
        assert events == ["started account"]
        assert output.out == ""
        assert output.err == "starting pairing for channel main on claude-a\n"


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["new", "resume"])
def test_selected_launch_ignores_inherited_and_default_bot_folders(home: Path, repo: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    for default in (home / "claude/channels/telegram", home / ".claude/channels/telegram"):
        default.mkdir(parents=True)
        (default / ".env").write_text("TELEGRAM_BOT_TOKEN=123:decoy", encoding="utf-8")
    monkeypatch.setenv("TELEGRAM_STATE_DIR", str(home / ".claude/channels/telegram"))
    monkeypatch.setenv("telegram_bot_token", "123:decoy")
    monkeypatch.chdir(repo)
    if mode == "resume":
        saved = write_saved_launch(repo, home)
        assert run(["--home", str(home), "--session", saved.id]) == 0
    else:
        assert run(["--home", str(home), "--guardian", "fixture", "--account", "claude-a"]) == 0
    record = json.loads(recording_account.read_text(encoding="utf-8"))
    assert record["environment"]["TELEGRAM_STATE_DIR"] == str(folder)
    assert record["environment"]["TELEGRAM_BOT_TOKEN"] is False
    assert record["receipt"]["channel"] == "main"


@pytest.mark.integration
def test_contaminated_unselected_kind_refuses_before_starting_the_selected_listener(
    home: Path, repo: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = _settings_io.load(home)
    renamed_channel(home, tmp_path, monkeypatch)
    save_settings(home, settings)
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    empty = home / ".legion/channels/fixture-renamed/.none"
    empty.mkdir(parents=True)
    (empty / "decoy").touch()
    bridges = []
    real_popen = subprocess.Popen

    def child(words: list[str], **kwargs: Any) -> Any:
        if words[1:3] == ["-m", "legion.cli"]:
            bridges.append(words)
            return SimpleNamespace(pid=4294967295, kill=lambda: None, wait=lambda **_kwargs: None)
        return real_popen(words, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", child)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "codex-a"]) == 1
    assert f"{empty} must be empty" in capsys.readouterr().err
    assert not bridges
    assert not recording_account.exists()
    assert (empty / "decoy").is_file()


@pytest.mark.integration
def test_claude_receiver_stops_without_warning_on_normal_close(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    launch = LaunchPlan(repo, account="claude-a", arguments=[], guardian="fixture", tool="claude", channels={"telegram": "main"})
    seen = threading.Event()
    exit_observed = threading.Event()
    watch_receiver = _receivers.watch_receiver
    receiver_checks = 0

    def observe_receiver(pid_file: Path, stop: Callable[[], bool], *, wait: Callable[[float], bool], clock: Callable[[], float], home: Path) -> bool:
        def observe_wait(seconds: float) -> bool:
            # The grace period starts only after the watcher has observed the exit.
            if seconds == _receivers.RECEIVER_EXIT_GRACE:
                exit_observed.set()
            return wait(seconds)

        return watch_receiver(pid_file, stop, wait=observe_wait, clock=clock, home=home)

    monkeypatch.setattr(_receivers, "watch_receiver", observe_receiver)

    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) as receiver:

        class ObservedProcess(psutil.Process):
            def status(self):
                nonlocal receiver_checks
                status = super().status()
                if self.pid == receiver.pid:
                    receiver_checks += 1
                    if receiver_checks == 2:
                        seen.set()
                return status

        def child(*_args: object, before_start: Any, launch_id: str, **_kwargs: object) -> int:
            (folder / "bot.pid").write_text(str(receiver.pid), encoding="utf-8")
            before_start({"LEGION_LAUNCH_ID": launch_id})
            eventually(seen.is_set, "receiver watcher to find the running receiver")
            receiver.kill()
            receiver.wait(timeout=5)
            eventually(exit_observed.is_set, "receiver watcher to observe receiver exit", timeout=5)
            return 0

        monkeypatch.setattr(psutil, "Process", ObservedProcess)
        monkeypatch.setattr(_start, "run_account", child)
        try:
            assert _start.start_launch(launch, stores=Stores(home)) == 0
            assert "telegram: receiver for channel" not in capsys.readouterr().err
        finally:
            if receiver.poll() is None:
                receiver.kill()
            receiver.wait(timeout=5)


@pytest.mark.integration
@pytest.mark.parametrize(
    ("exit_code", "send_fails", "expected_starts", "reason"),
    [
        (1, False, 6, "the listener stopped 6 times in 10 minutes"),
        (1, True, 6, "the listener stopped 6 times in 10 minutes"),
        (_receivers.CONFLICT, False, 1, "another receiver is polling this bot"),
        (_receivers.UNAUTHORIZED, True, 1, "the bot token was rejected"),
        (_receivers.STOPPED, False, 1, ""),
    ],
)
def test_codex_listener_warns_once_on_the_bound_chat_unless_stopped_intentionally(
    repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], exit_code: int, send_fails: bool, expected_starts: int, reason: str
) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    script = recording_account.parent / "bin/record.py"
    with script.open("a", encoding="utf-8") as stream:
        stream.write("import time\ntime.sleep(2)\n")
    monkeypatch.setattr(_receivers, "RESTART_DELAY", 0)
    starts = []
    sends = []
    timeouts = []

    def crashed(*_args: object) -> SimpleNamespace:
        starts.append(1)
        return SimpleNamespace(pid=os.getpid() + 1_000_000, poll=lambda: exit_code, kill=lambda: None, wait=lambda **_: exit_code)

    def post(_token, method, fields, files, **options):
        if method in ("getMyCommands", "setMyCommands"):
            return [] if method == "getMyCommands" else True
        sends.append((method, fields, files))
        timeouts.append(options.get("timeout"))
        if send_fails:
            raise _telegram.TelegramError("fixture send failed")
        return {"message_id": 7}

    monkeypatch.setattr(_receivers, "start_listener", crashed)
    monkeypatch.setattr(_telegram, "call_bot", post)
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--guardian", "fixture", "--account", "codex-a"]) == 0
    assert len(starts) == expected_starts
    lines = capsys.readouterr().err.splitlines()
    if not reason:
        assert not sends
        assert lines == ["starting overseer: codex-a, channel main", f"session {saved_launch(repo, home).id}", "checking: telegram menu"]
        return
    assert sends == [("sendMessage", {"chat_id": "123", "text": f"Telegram stopped listening for this session: {reason}. Close and reopen it to hear you again."}, [])]
    assert lines.count(f"telegram: {reason}; close and reopen this session") == 1
    assert len(timeouts) == 1
    assert timeouts[0] is not None
    assert 0 < timeouts[0] <= _receivers.WARNING_SECONDS + 1e-6  # float rounding
    assert lines.count("Telegram: fixture send failed") == (1 if send_fails else 0)


@pytest.mark.integration
@pytest.mark.parametrize("scenario", ["send-fails", "stopped", "removed", "changed", "unreadable"])
def test_claude_receiver_warning_while_the_fake_tool_runs(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], scenario: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    script = recording_account.parent / "bin/record.py"
    with script.open("a", encoding="utf-8") as stream:
        stream.write("import time\ntime.sleep(2)\n" if scenario != "stopped" else "")
    monkeypatch.setattr(_receivers, "RECEIVER_START_TIMEOUT", 60 if scenario == "stopped" else 1)
    sends = []

    def post(_token, method, fields, files, **_options):
        if method == "getMyCommands":
            if scenario == "removed":
                _channel.remove(SessionStore(home), "main")
            if scenario == "changed":
                settings = _settings_io.load(home)
                settings.channels[0] = settings.channels[0].model_copy(update={"target": "456"})
                save_settings(home, settings)
            if scenario == "unreadable":
                _home.settings_path(home).write_text("{", encoding="utf-8")
            return []
        if method == "setMyCommands":
            return True
        sends.append((method, fields, files))
        raise _telegram.TelegramError("fixture send failed")

    monkeypatch.setattr(_telegram, "call_bot", post)
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--guardian", "fixture", "--account", "claude-a"]) == 0
    output = capsys.readouterr()
    if scenario in ("stopped", "removed"):
        assert sends == []
        assert output.err.splitlines() == ["starting overseer: claude-a, channel main", f"session {saved_launch(repo, home).id}", "checking: telegram menu"]
    else:
        assert sends == [("sendMessage", {"chat_id": "123", "text": "Telegram stopped listening for this session: receiver for channel main stopped. Close and reopen it to hear you again."}, [])]
        assert output.err.splitlines() == [
            "starting overseer: claude-a, channel main",
            f"session {saved_launch(repo, home).id}",
            "checking: telegram menu",
            "telegram: receiver for channel main stopped; close and reopen this session",
            "Telegram: fixture send failed",
        ]


@pytest.mark.integration
@pytest.mark.parametrize("pairing", [False, True])
def test_intentional_stop_sends_no_receiver_failure_warning(
    repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], pairing: bool
) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    if pairing:
        settings = _settings_io.load(home)
        save_settings(home, settings.model_copy(update={"channels": []}))
        scripted_input(monkeypatch, "")
    script = recording_account.parent / "bin/record.py"
    with script.open("a", encoding="utf-8") as stream:
        stream.write("import time\nfrom legion.core._stop_event import raise_stop\nraise_stop(Path(environment['LEGION_HOME']))\ntime.sleep(30)\n")
    monkeypatch.setattr(_receivers, "RECEIVER_START_TIMEOUT", 15)
    monkeypatch.setattr(_stop_event, "CHECK_SECONDS", 2)

    def post(_token: str, method: str, _fields: dict[str, str], _files: list[tuple[str, Path]]) -> JsonValue:
        assert not pairing, "pairing contacted Telegram"
        if method == "getMyCommands":
            return []
        assert method == "setMyCommands", "an intentional stop tried to send a receiver warning"
        return True

    monkeypatch.setattr(_telegram, "call_bot", post)
    monkeypatch.chdir(repo)
    args = ["--home", str(home), "--guardian", "fixture", "--account", "claude-a"]
    if pairing:
        args.extend(["--pair", "main"])
    assert run(args) == 0
    out = capsys.readouterr()
    start = "starting pairing for channel main on claude-a" if pairing else "starting overseer: claude-a, channel main"
    assert out.err.splitlines() == [start, *([] if pairing else [f"session {saved_launch(repo, home).id}", "checking: telegram menu"]), _launch.UPDATE_STOP]
    assert "launched " not in out.out
    assert "failed with exit code" not in out.err


def test_continuation_refuses_an_unavailable_account(home: Path, repo: Path, launched: list, capsys: pytest.CaptureFixture[str]) -> None:
    session = SessionStore(home).create_session("fixture", "codex", "removed", repo / "missing")
    assert run(["--home", str(home), "--session", session.id]) == 1
    assert capsys.readouterr().err == f"Error: Account removed for session {session.id} is unavailable. Run `legion`, pick the session and choose an account.\n"
    assert SessionStore(home).list_sessions(pytest.fail) == [session]
    assert not launched


@pytest.mark.parametrize(("keys", "expected"), [("\x1b[B\r", "codex-a"), ("\x1b[Ba\r", "claude-a"), ("", "claude-a")])
def test_missing_folder_starts_a_conversation_from_here(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], keys: str, expected: str) -> None:
    store = SessionStore(home)
    session = seed_session(home, repo / "missing", "codex-a")
    calls = fake_account(monkeypatch, 0)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(limits, "limits", lambda *_args, **_kwargs: [])
    argv = ["--home", str(home)]
    if keys:
        with terminal_keys(monkeypatch, keys, rows=30):
            assert run(argv) == 0
    else:
        store.create_conversation(session.id, "codex", "", repo / "missing", open_chat=True)
        assert run([*argv, "--session", session.id, "--account", expected, "--no-channel"]) == 0
    [call] = calls
    assert call[0] == expected
    assert call[3] == repo
    assert store.read(session.id).conversations[0].folder == repo
    if expected == "codex-a":
        assert "starting a new conversation in the current folder" in capsys.readouterr().err


def test_continue_warns_about_an_unreadable_conversation(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    store = SessionStore(home)
    session = seed_session(home, repo, "codex-a", THREAD)
    codex_transcript(home, THREAD)
    broken = store.create_conversation(session.id, "claude", "claude-a", repo)
    (store.sessions_folder() / session.id / "conversations" / f"{broken.id}.json").write_text("{", encoding="utf-8")
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--session", session.id, "--no-channel"]) == 0
    assert calls[0][1][:2] == ["resume", THREAD]
    assert f"session {session.id} conversation record is unreadable" in capsys.readouterr().err


@pytest.mark.parametrize("missing_account", [False, True])
def test_console_continues_the_session_on_another_account(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, missing_account: bool) -> None:
    settings = _settings_io.load(home)
    settings.channels = []
    save_settings(home, settings)
    source = SessionStore(home).create_session("fixture", "codex", "removed" if missing_account else "codex-a", repo)
    SessionStore(home).save_conversation_thread(source.id, source.conversations[0].id, THREAD)
    SessionStore(home).save_handoff(source.id, "## Now\nReview the release.\n", tags=SessionStore(home).read_handoff(source.id).tags)
    calls = fake_account(monkeypatch, 0)
    monkeypatch.chdir(repo.parent)
    monkeypatch.setattr(limits, "limits", lambda *_args, **_kwargs: [])
    keys = "\x1b[B\r\r" if missing_account else "\x1b[Ba\r"
    with terminal_keys(monkeypatch, keys, rows=30) as screen:
        assert run(["--home", str(home)]) == 0
    assert "Continue on" in screen.getvalue()
    assert source.id in screen.getvalue()
    assert ("is unavailable" in screen.getvalue()) == missing_account
    assert calls[0][0] == "claude-a"
    assert calls[0][3] == repo
    assert calls[0][1][-1] == "start overseer"
    assert "--resume" not in calls[0][1]
    [continued] = SessionStore(home).list_sessions(pytest.fail)
    assert continued.id == source.id
    assert [item.account for item in continued.conversations] == ["claude-a", source.conversations[0].account]
    assert continued.conversations[1].thread == THREAD
    assert SessionStore(home).read_handoff(continued.id).text == "## Now\nReview the release.\n"


@pytest.mark.parametrize("fails", [False, True])
def test_continue_a_session_without_conversations(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, fails: bool) -> None:
    store = SessionStore(home)
    short_id = "7c1e"
    path = store.sessions_folder() / short_id / "session.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "id": short_id,
                "guardian": "fixture",
                "created": "2025-01-01T10:00:00+00:00",
                "title": "Review",
                "title_by_owner": True,
                "pinned": True,
                "account": "unused",
                "tool": "unused",
                "folder": "unused",
            }
        ),
        encoding="utf-8",
    )
    handoff = "## Now\nCarry this work forward."
    store.save_handoff(short_id, handoff, tags=store.read_handoff(short_id).tags)
    before = store.read(short_id)
    assert not before.conversations
    assert before.last_activity == before.created
    calls = fake_account(monkeypatch, 0, fails=fails)
    with pytest.raises(OverseerError, match="Choose an account"):
        prepare_continuation(LaunchRequest(repo), short_id, Stores(home))
    agent = next(agent for agent in _settings_io.load(home).agents if agent.id == "codex-a")
    stores = Stores(home)
    launch = prepare_continuation(LaunchRequest(repo, account=agent.id, tool=agent.tool, no_channel=True), short_id, stores)
    if fails:
        with pytest.raises(OSError, match="fixture failed"):
            _start.start_launch(launch, stores=stores)
        assert store.read(short_id) == before
    else:
        assert _start.start_launch(launch, stores=stores) == 0
        after = store.read(short_id)
        assert replace(after, conversations=()) == before
        [conversation] = after.conversations
        assert (conversation.account, conversation.folder) == ("codex-a", repo)
    assert store.read_handoff(short_id).text == handoff
    assert len(calls) == 1


def test_switching_back_reuses_the_earlier_conversation(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SessionStore(home)
    session = seed_session(home, repo, "codex-a", THREAD)
    codex_transcript(home, THREAD)
    other = store.create_conversation(session.id, "claude", "claude-a", repo)
    calls = fake_account(monkeypatch, 0)
    agent = next(agent for agent in _settings_io.load(home).agents if agent.id == "codex-a")
    assert _start.start_launch(prepare_continuation(LaunchRequest(repo, account=agent.id, tool=agent.tool, no_channel=True), session.id, Stores(home)), stores=Stores(home)) == 0
    assert calls[0][1][:2] == ["resume", THREAD]
    assert [item.id for item in store.read(session.id).conversations] == [session.conversations[0].id, other.id]


@pytest.mark.parametrize("arguments", [(), ("--model", "example")])
def test_continue_selects_the_named_session_and_channels(home: Path, repo: Path, launched: list, arguments: tuple[str, ...]) -> None:
    seed_session(home, repo, "claude-a", THREAD)
    session = seed_session(home, repo, "codex-a", THREAD)
    other = repo.parent / "other"
    seed_session(home, other, "copilot-a", THREAD)
    seed_session(home, repo, "copilot-a", THREAD, guardian="second")
    codex_transcript(home, THREAD)
    assert run(["--home", str(home), "--session", session.id, *[f"--argument={value}" for value in arguments]]) == 0
    launch = launched[0][1]
    assert launch.session_id == session.id
    assert launch.arguments == ["resume", THREAD, *arguments]
    assert launch.channels == {"telegram": "main"}


@pytest.mark.integration
def test_explicit_filters_start_fresh_and_keeps_the_subfolder(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_session(home, repo, "codex-a", THREAD)
    sub = repo / "src"
    sub.mkdir()
    with terminal_keys(monkeypatch, "\r"):
        assert run(["--home", str(home), "--repo", str(sub), "--tool", "claude", "--no-channel"]) == 0
    assert launched[0][0] == sub.resolve()
    assert not launched[0][1].session_id
    assert launched[0][1].account == "claude-a"


@pytest.mark.parametrize("problem", ["missing record", "unreadable record"])
def test_lost_session_is_named_without_starting_another_one(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], problem: str) -> None:
    settings = _settings_io.load(home)
    settings.agents = [agent for agent in settings.agents if agent.id == "codex-a"]
    settings.channels = []
    save_settings(home, settings)
    session = seed_session(home, repo, "codex-a", THREAD)
    folder = SessionStore(home).sessions_folder() / session.id
    if problem == "missing record":
        (folder / "session.json").unlink()
    if problem == "unreadable record":
        (folder / "session.json").write_text("{", encoding="utf-8")
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--session", session.id]) == 1
    output = capsys.readouterr().err
    assert f"Session {session.id} is missing or unreadable" in output
    assert not calls
    assert list(SessionStore(home).sessions_folder().iterdir()) == [folder]


@pytest.mark.parametrize("evidence", ["same", "missing", "different"])
def test_copilot_overseer_session_arguments(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, evidence: str) -> None:
    if evidence != "missing":
        folder = home / "copilot/session-state" / (THREAD if evidence == "same" else "rival")
        folder.mkdir(parents=True)
        (folder / "workspace.yaml").write_text(f"name: {THREAD}\n", encoding="utf-8")
    session = seed_session(home, repo, "copilot-a", THREAD)
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--session", session.id]) == 0
    [(account, arguments, _, _, _, _)] = calls
    assert account == "copilot-a"
    if evidence == "same":
        assert f"--resume={THREAD}" in arguments
    else:
        thread = SessionStore(home).read(session.id).conversations[0].thread
        assert thread != THREAD
        assert f"--session-id={thread}" in arguments


@pytest.mark.parametrize("unavailable_thread", ["", "missing"])
def test_copilot_reopens_a_selected_conversation_without_a_hook(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], unavailable_thread: str) -> None:
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "copilot-a"]) == 0
    first = saved_launch(repo, home)
    thread = calls[0][1][0].split("=")[1]
    (home / "copilot/session-state" / thread).mkdir(parents=True)
    assert SessionStore(home).read(first.id).conversations[0].thread == thread

    latest = seed_session(home, repo, "claude-a", unavailable_thread)
    assert run(["--home", str(home), "--session", first.id]) == 0
    assert calls[1][0] == "copilot-a"
    assert calls[1][1][0] == f"--resume={thread}"
    assert saved_launch(repo, home).id == first.id
    assert latest.id not in capsys.readouterr().err


@pytest.mark.parametrize("record", ["missing", "conversation gone"])
def test_codex_recovers_conversation_in_the_same_session(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], record: str) -> None:
    seed_session(home, repo, "codex-a", THREAD)
    codex_transcript(home, THREAD)
    latest = seed_session(home, repo, "codex-a")
    SessionStore(home).edit_session(latest.id, lambda session: replace(session, title="Review"))
    handoff = "## Now\nCarry this work forward."
    SessionStore(home).save_handoff(latest.id, handoff, tags=SessionStore(home).read_handoff(latest.id).tags)
    if record == "conversation gone":
        SessionStore(home).save_conversation_thread(latest.id, latest.conversations[0].id, "22222222-2222-2222-2222-222222222222")

    def account(_agent: Agent, arguments: list[str], _home: Path, *, launch_id: str, before_start: Callable[[dict[str, str]], None], after_start: Callable[[], None], **_options: object) -> int:
        assert "resume" not in arguments
        environment = {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch_id}
        before_start(environment)
        after_start()
        receipt = _launch_record.read_guardian_launch(home, launch_id)
        assert receipt is not None
        assert receipt.session_id == latest.id
        assert receipt.call_id in mode_text(environment, {"hook_event_name": "SessionStart", "source": "startup", "session_id": "fresh-thread"})
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    assert run(["--home", str(home), "--session", latest.id, "--no-channel"]) == 0
    output = capsys.readouterr().err
    assert f"Session {latest.id} is opening a new conversation" in output
    assert "approve the legion hooks once with /hooks" in output
    [conversation] = SessionStore(home).read(latest.id).conversations
    assert conversation.id == latest.conversations[0].id
    assert conversation.thread == "fresh-thread"
    assert SessionStore(home).read_handoff(latest.id).text == handoff
    sessions = SessionStore(home).list_sessions(pytest.fail)
    assert len(sessions) == 2
    assert next(item for item in sessions if item.id == latest.id).title == "Review"


def test_restarting_claude_updates_the_same_conversation_after_start(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SessionStore(home)
    session = seed_session(home, repo, "claude-a", THREAD)
    args = ["--home", str(home), "--session", session.id, "--no-channel"]
    fake_account(monkeypatch, 0, fails=True)
    assert run(args) == 1
    assert store.read(session.id).conversations == session.conversations
    calls = fake_account(monkeypatch, 0)
    assert run(args) == 0
    [conversation] = store.read(session.id).conversations
    assert conversation.id == session.conversations[0].id
    assert calls[0][1][:2] == ["--session-id", conversation.thread]
    assert conversation.thread
    assert conversation.thread != THREAD


def test_no_channel_starts_a_new_session(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_session(home, repo, "codex-a", THREAD)
    codex_transcript(home, THREAD)
    with terminal_keys(monkeypatch, "\r\r"):
        assert run(["--home", str(home), "--repo", str(repo), "--no-channel"]) == 0
    assert not launched[0][1].session_id
    assert not launched[0][1].channels


@pytest.mark.parametrize("name", ["sessions", "archived_sessions"])
def test_codex_reopens_conversation_from_linked_folder(home: Path, repo: Path, launched: list, name: str) -> None:
    folder = home / "transcripts"
    transcript = folder / "2026/01/01" / f"rollout-fixture-{THREAD}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.touch()
    link = home / "codex" / name
    link.parent.mkdir(exist_ok=True)
    make_link(link, folder)
    session = seed_session(home, repo, "codex-a", THREAD)
    assert run(["--home", str(home), "--session", session.id]) == 0
    assert launched[0][1].session_id == session.id
    assert launched[0][1].arguments[:2] == ["resume", THREAD]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("tool", "prefix"),
    [
        ("claude", ["--resume", THREAD]),
        ("codex", ["resume", THREAD]),
        ("copilot", [f"--resume={THREAD}"]),
    ],
)
def test_overseer_name_arguments_follow_the_tool_descriptor(home: Path, repo: Path, launched: list, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, prefix: list[str]) -> None:
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    path = plugin / "skills" / f"legion-{tool}" / "tool.json"
    descriptor = json.loads(path.read_bytes())
    descriptor["overseerNameArgs"] = {"arguments": ["--fixture-title={name}"], "onResume": True}
    path.write_text(json.dumps(descriptor), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    if tool == "claude":
        transcript = home / "claude" / "projects" / "project" / f"{THREAD}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.touch()
    if tool == "copilot":
        (home / "copilot/session-state" / THREAD).mkdir(parents=True)
    if tool == "codex":
        codex_transcript(home, THREAD)
    session = seed_session(home, repo, f"{tool}-a", THREAD)

    settings = _settings_io.load(home)
    settings.channels = []
    save_settings(home, settings)
    assert run(["--home", str(home), "--session", session.id]) == 0
    assert launched[0][1].arguments == [*prefix, "--fixture-title=fixture · my project"]


def test_explicit_start_creates_another_session_on_the_same_account(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    previous = seed_session(home, repo, "codex-a", THREAD)
    codex_transcript(home, THREAD)
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "codex-a", "--no-channel"]) == 0
    new, old = SessionStore(home).list_sessions(pytest.fail)
    assert old == previous
    assert new.id != old.id
    assert calls[0][1] == ["start overseer"]


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_restart_reuses_the_latest_observed_conversation(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    different = "22222222-2222-2222-2222-222222222222"
    settings = _settings_io.load(home)
    settings.agents = [agent for agent in settings.agents if agent.tool == tool]
    settings.channels = []
    save_settings(home, settings)
    calls: list[list[str]] = []
    receipts: list[_launch_record.GuardianLaunch] = []

    def account(_account: Agent, words: list[str], *_args: object, launch_id: str, before_start: Callable[[dict[str, str]], None], after_start: Callable[[], None], **_options: object) -> int:
        calls.append(words)
        environment = {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch_id}
        before_start(environment)
        after_start()
        receipt = _launch_record.read_guardian_launch(home, launch_id)
        assert receipt is not None
        assert receipt.session_id
        receipts.append(receipt)
        if tool == "copilot":
            initial = words[0].split("=")[1]
            event = {"sessionId": initial, "source": "startup" if len(calls) == 1 else "resume"}
            changed_event = {"sessionId": different, "source": "new"}
        else:
            initial = words[1] if tool == "claude" or len(calls) > 1 else THREAD
            event = {"session_id": initial, "source": "startup" if len(calls) == 1 else "resume", "hook_event_name": "SessionStart"}
            changed_event = event | {"session_id": different, "source": "clear"}
        mode_text(environment, event)
        assert SessionStore(home).read(receipt.session_id).conversations[0].thread == initial
        mode_text(environment, changed_event)
        assert SessionStore(home).read(receipt.session_id).conversations[0].thread == different
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    with terminal_keys(monkeypatch, "\r\r"):
        assert run(["--home", str(home), "--repo", str(repo), "--no-channel"]) == 0
    first = saved_launch(repo, home)
    if tool == "codex":
        codex_transcript(home, different)
    elif tool == "claude":
        transcript = home / "claude" / "projects" / "fixture" / f"{different}.jsonl"
        transcript.parent.mkdir(parents=True)
        transcript.touch()
    else:
        (home / "copilot/session-state" / different).mkdir(parents=True)
    assert run(["--home", str(home), "--session", first.id]) == 0
    assert receipts[0].session_id == receipts[1].session_id == first.id
    assert receipts[0].launch_id != receipts[1].launch_id
    assert saved_launch(repo, home).created == first.created
    assert saved_launch(repo, home).last_activity >= first.last_activity
    expected = {"claude": ["--resume", different], "codex": ["resume", different], "copilot": [f"--resume={different}"]}[tool]
    assert calls[1][: len(expected)] == expected


@pytest.mark.integration
@pytest.mark.parametrize("code", [0, 3, 5])
def test_child_exit_is_preserved(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], code: int) -> None:
    monkeypatch.chdir(repo)
    session = seed_session(home, repo, "codex-a", THREAD)
    codex_transcript(home, THREAD)
    token = home / ".legion/channels/telegram/main/.env"
    token.parent.mkdir(parents=True)
    token.touch()
    calls = fake_account(monkeypatch, code)
    assert run(["--home", str(home), "--session", session.id]) == code
    assert len(calls) == 1
    captured = capsys.readouterr()
    assert ("launched " in captured.out) == (code == 0)
    if code:
        assert f"the launch failed with exit code {code}" in captured.err
        assert SessionStore(home).read(saved_launch(repo, home).id).conversations[0].thread == THREAD


@pytest.mark.integration
def test_failed_launch_starts_fresh_next_time(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(home)
    settings.channels = []
    save_settings(home, settings)
    codes = iter([5, 0])
    arguments: list[list[str]] = []

    def account(_account: str, words: list[str], *_args: object, after_start: Callable[[], None], **_options: object) -> int:
        after_start()
        arguments.append(words)
        return next(codes)

    monkeypatch.chdir(repo)
    monkeypatch.setattr(_start, "run_account", account)
    assert run(["--home", str(home), "--guardian", "fixture", "--account", "codex-a", "--no-channel"]) == 5
    assert SessionStore(home).read(saved_launch(repo, home).id).conversations[0].thread == ""
    with terminal_keys(monkeypatch, "\r\r\r", "1\n"):
        assert run(["--home", str(home)]) == 0
    assert arguments == [["start overseer"], ["start overseer"]]


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["claude", "codex"])
def test_bot_readiness_never_reads_token(home: Path, repo: Path, recording_account: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tool: str) -> None:
    renamed_channel(home, tmp_path, monkeypatch)
    folder = home / ".legion/channels/fixture-renamed/main"
    folder.mkdir(parents=True)
    token = folder / "secret.txt"
    token.touch()
    original = Path.open

    def guarded(path: Path, *args: Any, **kwargs: Any) -> Any:
        assert path != token, "readiness opened the token"
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", guarded)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", f"{tool}-a"]) == 0
    assert capsys.readouterr().err.splitlines() == [f"starting overseer: {tool}-a, channel main", f"session {saved_launch(repo, home).id}"]
    assert token.stat().st_size == 0
    assert recording_account.exists()


def test_claude_name_without_guardian_uses_repository_folder(home: Path) -> None:
    settings = _settings_io.load(home)
    launch = build_plan(LaunchRequest(home.parent / "my project", no_channel=True), settings, settings.agents[0], home, folder=home.parent / "my project", guardian="")
    assert launch.arguments[0] == "--session-id"
    assert str(UUID(launch.arguments[1])) == launch.arguments[1]
    assert launch.arguments[2:] == ["--name", "my project"]


@pytest.mark.integration
def test_repeated_explicit_channel_does_not_repeat_arguments(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    token = home / ".legion/channels/telegram/main/.env"
    token.parent.mkdir(parents=True)
    token.touch()
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "claude-a", "--channel", "main", "--channel", "main"]) == 0
    assert calls[0][1].count("--channels") == 1


@pytest.mark.integration
def test_bare_launch_connects_the_guardians_channel_of_each_supported_kind(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    token = home / ".legion/channels/telegram/main/.env"
    token.parent.mkdir(parents=True)
    token.touch()
    calls = fake_account(monkeypatch, 0)
    plugin = tmp_path / "plugin"
    skills = plugin / "skills"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", skills)
    fourth = skills / "legion-fourth"
    fixture = Path(__file__).resolve().parents[2] / "fixtures/tools/legion-fourth"
    shutil.copytree(fixture, fourth)
    (fourth / "plan.py").write_text("INTERACTIVE_MODES = ()\nNONINTERACTIVE_MODES = set()\n", encoding="utf-8")
    index = json.loads((_validate.PLUGIN_ROOT / "tools.json").read_bytes())
    index["tools"].append({"id": "fourth"})
    (plugin / "tools.json").write_text(json.dumps(index), encoding="utf-8")
    extra = skills / "legion-fixture"
    extra.mkdir()
    literals = ["--channels", "second value", "", "2026-11-19", "semi;literal", "quote'value"]
    (extra / "channel.json").write_text(json.dumps({"schemaVersion": 1, "id": "fixture"}), encoding="utf-8")
    (extra / "references/tools").mkdir(parents=True)
    (extra / "references/tools/claude.md").write_text("~~~json\n" + json.dumps({"attach": literals}) + "\n~~~", encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", plugin)
    settings = _settings_io.load(home)
    settings.agents.append(settings.agents[0].model_copy(update={"id": "fourth-a", "tool": "fourth"}))
    settings.channels.append(settings.channels[0].model_copy(update={"id": "extra", "kind": "fixture"}))
    save_settings(home, settings)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "fourth-a", "--channel", "main"]) == 1
    assert "does not support tool 'fourth'" in capsys.readouterr().err
    assert not calls
    reference = skills / "legion-telegram/references/tools/fourth.md"
    reference.parent.mkdir(exist_ok=True)
    reference.write_text('~~~json\n{"attach":["--listen"]}\n~~~\n\nReceive messages directly.', encoding="utf-8")
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "fourth-a", "--channel", "main"]) == 0
    assert "--listen" in calls[-1][1]
    reference.unlink()
    assert (
        run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "fourth-a", "--argument=--account", "--argument=account value", "--argument=", "--argument=2026-11-19"])
        == 0
    )
    assert calls[-1][1] == ["--account", "account value", "", "2026-11-19", "--interactive", "space value", "start overseer"]
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "claude-a", "--channel", "main", "--channel", "extra", "--channel", "extra"]) == 0
    args = calls[-1][1]
    assert args[2:] == ["--name", "fixture · my project", "--channels", "plugin:telegram@claude-plugins-official", *literals, "--", "start overseer"]
    saved = write_saved_launch(repo, home)
    assert run(["--home", str(home), "--session", saved.id]) == 0
    assert calls[-1][1][2:] == args[2:]


@pytest.mark.integration
@pytest.mark.parametrize("foundry", [False, True])
def test_unsupported_tool_and_foundry_never_connect(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, foundry: bool) -> None:
    account = "copilot-a"
    if foundry:
        account = "claude-a"
        path = _home.settings_path(home)
        data = json.loads(path.read_text(encoding="utf-8"))
        data["agents"][0]["provider"] = {"kind": "foundry", "endpoint": "https://example.invalid", "default": "a", "deployments": [{"name": "a"}]}
        path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--guardian", "fixture", "--account", account]) == 0
    launch = launched[-1][1]
    assert "--channels" not in launch.arguments
    assert launch.channels == {}


@pytest.mark.integration
def test_deleted_guardian_profile_leaves_other_guardians_launching_and_status_listing_the_row(
    home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    GuardianStore(home).guardian_profile("fixture").unlink()
    seed_guardian(home, "other", "# Other")
    path = _home.settings_path(home)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["channels"].append(data["channels"][0] | {"id": "other-main", "guardian": "other"})
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--guardian", "other", "--account", "claude-a"]) == 0
    launch = launched[-1][1]
    assert launch.channels == {"telegram": "other-main"}
    assert run(["--home", str(home), "status", "--json"]) == 0
    issues = json.loads(capsys.readouterr().out)["data"]["issues"]
    assert any(issue["code"] == "guardian.invalid" and "fixture/profile.md is missing" in issue["message"] for issue in issues)
    assert run(["--home", str(home), "channel", "list"]) == 0
    assert ["main", "telegram", "fixture", "claude,", "codex"] in [line.split() for line in capsys.readouterr().out.splitlines()]


@pytest.mark.integration
def test_same_terminal_inherits_console_and_cleans_environment(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    markers = {
        "NO_COLOR": "1",
        "TERM": "dumb",
        "LEGION_ROLE": "member",
        "LEGION_TASK": "task.md",
        "VIRTUAL_ENV": sys.prefix,
        "UV_PROJECT_ENVIRONMENT": sys.prefix,
    }
    for name, value in markers.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("CLAUDE_CODE_FIXTURE", "x")
    scripts = sysconfig.get_path("scripts")
    git = shutil.which("git")
    assert git is not None
    owner_bin = str(Path(git).parent)
    monkeypatch.setenv("PATH", os.pathsep.join([scripts, owner_bin, scripts + os.sep]))
    launch = LaunchPlan(repo, account="copilot-a", tool="copilot", guardian="fixture", arguments=["x"])
    before = dict(os.environ)
    cwd = Path.cwd()
    accounts = fake_account(monkeypatch, 7)
    assert _start.start_launch(launch, stores=Stores(home)) == 7
    [(_account, _arguments, child_home, child_cwd, environment, channels)] = accounts
    assert not any(name in environment for name in markers)
    assert environment["CLAUDE_CODE_FIXTURE"] == "x"
    assert environment["PATH"] == owner_bin
    assert channels == {}
    assert (child_home, child_cwd) == (home, repo)
    assert dict(os.environ) == before
    assert Path.cwd() == cwd


@pytest.mark.parametrize("started", [False, True])
def test_only_a_tool_that_never_started_loses_its_new_session(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, started: bool) -> None:
    def account(*_args: object, after_start: Callable[[], None], **_options: object) -> int:
        if not started:
            raise OSError("fixture could not start")
        after_start()
        return 9

    monkeypatch.setattr(_start, "run_account", account)
    launch = LaunchPlan(repo, account="codex-a", tool="codex", arguments=[], guardian="fixture", thread=THREAD)
    if started:
        assert _start.start_launch(launch, stores=Stores(home)) == 9
        assert saved_launch(repo, home).conversations[0].thread == THREAD
    else:
        with pytest.raises(OSError, match="fixture could not start"):
            _start.start_launch(launch, stores=Stores(home))
        assert SessionStore(home).list_sessions(pytest.fail) == []
        assert not any(SessionStore(home).sessions_folder().iterdir())
    assert not launch.session_id
    assert not launch.conversation_id


def test_failed_first_start_keeps_a_session_used_by_another_launch(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = LaunchPlan(repo, account="codex-a", tool="codex", arguments=[], guardian="fixture", thread=THREAD)
    codex_transcript(home, THREAD)

    def account(*_args: object, launch_id: str, after_start: Callable[[], None], **_options: object) -> int:
        if launch_id == first.launch_id:
            session = saved_launch(repo, home)
            continuation = prepare_continuation(LaunchRequest(repo, no_channel=True), session.id, Stores(home))
            assert _start.start_launch(continuation, stores=Stores(home)) == 0
            raise OSError("fixture could not start the first tool")
        after_start()
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    with pytest.raises(OSError, match="fixture could not start the first tool"):
        _start.start_launch(first, stores=Stores(home))
    [session] = SessionStore(home).list_sessions(pytest.fail)
    assert session.conversations[0].thread == THREAD


@pytest.mark.integration
def test_continuation_uses_current_folder_when_repository_is_replaced(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = seed_session(home, repo, "codex-a", THREAD)
    destination = repo.with_name("moved")
    repo.rename(destination)
    make_link(repo, destination)

    calls = fake_account(monkeypatch, 0)
    assert _start.start_launch(prepare_continuation(LaunchRequest(repo.parent, no_channel=True), session.id, Stores(home)), stores=Stores(home)) == 0
    assert calls[0][3] == repo.parent


def test_continuation_refusal_explains_a_missing_guardian(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = seed_session(home, repo, "codex-a", THREAD, guardian="gone")
    codex_transcript(home, THREAD)
    with terminal_keys(monkeypatch, "\x1b[B\r\x1b\r", columns=160, rows=28) as screen:
        assert run(["--home", str(home)]) == 0
    assert "is missing, so restore the Guardian or choose New session" in screen.getvalue()
    assert f"❯ {session.id}" in screen.getvalue()


def test_error_after_the_tool_starts_does_not_reopen_the_page(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    write_saved_launch(repo, home)
    monkeypatch.chdir(repo)
    token = home / ".legion/channels/telegram/main/.env"
    token.parent.mkdir(parents=True)
    token.touch()

    def account(*_args: object, after_start: Callable[[], None], **_kwargs: object) -> int:
        assert "\x1b[?1049l" in screen.getvalue()
        after_start()
        raise OSError("fixture cleanup failed")

    monkeypatch.setattr(_start, "run_account", account)
    with terminal_keys(monkeypatch, "\x1b[B\r\x1b\r") as screen:
        assert run(["--home", str(home)]) == 1
    assert "fixture cleanup failed" in capsys.readouterr().err
    assert "Leave Legion?" not in screen.getvalue()


@pytest.mark.integration
def test_same_terminal_keeps_real_terminal_type(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TERM", "tmux-256color")
    launch = LaunchPlan(repo, account="copilot-a", tool="copilot", guardian="fixture", arguments=["x"])
    accounts = fake_account(monkeypatch, 0)
    assert _start.start_launch(launch, stores=Stores(home)) == 0
    [(_account, _arguments, _home_folder, _cwd, environment, _channels)] = accounts
    assert environment["TERM"] == "tmux-256color"


@pytest.mark.integration
@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_launched_overseer_adds_no_role_and_preserves_owner_shell(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    # Start from the owner's ordinary shell; no test-injected automation marker.
    assert "LEGION_ROLE" not in os.environ
    assert "LEGION_TASK" not in os.environ
    before = dict(os.environ)
    settings = _settings_io.load(home)
    agent = next(agent for agent in settings.agents if agent.tool == tool)
    launch = prepare_launch(LaunchRequest(repo, account=agent.id, tool=agent.tool, no_channel=True, arguments=("--model", "two words")), GuardianChoice("fixture", "explicit"), Stores(home), settings)
    bin_folder = home.parent / "limit-bin"
    bin_folder.mkdir()
    log_folder = home.parent / "limit-logs"
    log_folder.mkdir()
    for configured in settings.agents:
        write_executable(bin_folder, configured.tool, {"LEGION_FAKE_LOG": str(log_folder)})
    calls: list[Any] = []

    def account(account: Any, arguments: list[str], home_folder: Path, *, cwd: Path, environment: dict[str, str], guardian: str, launch_id: str, channels: dict[str, Path], **_kwargs: object) -> int:
        assert guardian
        assert len(launch_id) == 32
        assert channels == {}
        calls.append(account.id if isinstance(account, Agent) else account)
        assert (calls[-1], arguments, home_folder, cwd) == (agent.id, [*launch.arguments, *get_tool(tool).overseer_args, "start overseer"], _home.full_path(home), repo)
        with monkeypatch.context() as session:
            # Run the CLI under precisely the environment supplied to the agent.
            session.setattr(os, "environ", environment.copy())
            assert "LEGION_ROLE" not in os.environ
            session.setenv("PATH", str(bin_folder))
            assert run(["--home", str(home), "limits", "--id", agent.id]) == 0
            assert [log.name for log in log_folder.iterdir()] == ([] if tool == "claude" else [f"{tool}.jsonl"])
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    assert _start.start_launch(launch, stores=Stores(home)) == 0
    assert calls == [agent.id]
    assert dict(os.environ) == before
    with monkeypatch.context() as shell:
        shell.setenv("PATH", str(bin_folder))
        assert run(["--home", str(home), "limits"]) == 0
    assert {log.name for log in log_folder.iterdir()} == {"codex.jsonl", "copilot.jsonl"}
    assert dict(os.environ) == before


@pytest.mark.integration
@pytest.mark.parametrize("fails", [False, True])
def test_listener_surrounds_child_even_on_failure(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, fails: bool) -> None:
    events = []
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").touch()
    launch = LaunchPlan(repo, account="codex-a", tool="codex", guardian="fixture", arguments=[], channels={"telegram": "main"})
    real_popen = subprocess.Popen

    def wait(**_kwargs: object) -> None:
        assert os.getpid() in _stop_event.running(home)
        events.append("stop")

    def start(words: list[str], **kwargs: Any) -> Any:
        if words[1:3] != ["-m", "legion.cli"]:
            return real_popen(words, **kwargs)
        events.append("start")
        return SimpleNamespace(pid=123, poll=lambda: None, kill=lambda: None, wait=wait)

    monkeypatch.setattr(subprocess, "Popen", start)

    def child(*_args: object, before_start: Any, launch_id: str, **_kwargs: object) -> int:
        before_start({"LEGION_LAUNCH_ID": launch_id})
        events.append("session")
        if fails:
            raise OSError("fixture failed")
        return 5

    monkeypatch.setattr(_start, "run_account", child)
    if fails:
        with pytest.raises(OSError, match="fixture failed"):
            _start.start_launch(launch, stores=Stores(home))
    else:
        assert _start.start_launch(launch, stores=Stores(home)) == 5
    assert events == ["start", "session", "stop"]
    assert _stop_event.running(home) == []


@pytest.mark.integration
@pytest.mark.usefixtures("recording_account")
@pytest.mark.parametrize("stop_at", ["", "delay", "log_open"], ids=["normal_close", "update_during_restart_delay", "update_while_opening_restart_logs"])
def test_supervision_stops_before_the_registration_is_released(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], stop_at: str) -> None:
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    (folder / ".env").write_text("TELEGRAM_BOT_TOKEN=123:fixture\n", encoding="utf-8")
    monkeypatch.setattr(_telegram, "call_bot", lambda _token, method, _fields, _files: [] if method == "getMyCommands" else True)
    listener_pid = folder / "listener.pid"
    crashed = folder / "crashed"
    listener_script = folder / "fake_listener.py"
    listener_script.write_text(
        "import os, time\nfrom pathlib import Path\n"
        f"marker = Path({str(crashed)!r})\n"
        "if not marker.exists():\n"
        "    marker.touch()\n"
        "    raise SystemExit(1)\n"
        f"pid_file = Path({str(listener_pid)!r})\n"
        "pending_pid = pid_file.with_suffix('.tmp')\n"
        "pending_pid.write_text(str(os.getpid()), encoding='ascii')\n"
        "pending_pid.replace(pid_file)\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )
    actual_popen = subprocess.Popen
    stopped = []
    listener_children = []
    client_ready = threading.Event()

    def request_global_stop() -> None:
        assert client_ready.wait(10), "fake client never started"
        _stop_event.raise_stop(home)

    if stop_at == "delay":
        restart_delay = 99.0
        actual_wait_for_event = threading.Event.wait

        def wait_for_event(event: threading.Event, timeout: float | None = None) -> bool:
            if timeout == restart_delay:
                request_global_stop()
                # Finish the delay so the supervisor has to observe the marker itself.
                return False
            return actual_wait_for_event(event, timeout)

        monkeypatch.setattr(_receivers, "RESTART_DELAY", restart_delay)
        monkeypatch.setattr(threading.Event, "wait", wait_for_event)
    elif stop_at == "log_open":
        actual_open = Path.open

        def open_path(path: Path, *args: Any, **kwargs: Any) -> Any:
            if listener_children and path == folder / "listener.err":
                request_global_stop()
            return actual_open(path, *args, **kwargs)

        monkeypatch.setattr(_receivers, "RESTART_DELAY", 0)
        monkeypatch.setattr(Path, "open", open_path)

    def start(words: list[str], **kwargs: Any) -> Any:
        if words[1:3] == ["-m", "legion.cli"] and words[5:7] == ["channel", "listen"]:
            child = actual_popen([words[0], str(listener_script)], **kwargs)
            listener_children.append(child)
            actual_wait = child.wait

            def wait(**wait_kwargs: Any) -> int:
                code = actual_wait(**wait_kwargs)
                stopped.append((threading.get_ident(), _stop_event.running(home)))
                return code

            monkeypatch.setattr(child, "wait", wait)
            return child
        if kwargs.get("cwd") == repo and (kwargs.get("env") or {}).get("LEGION_LAUNCH_ID"):
            if stop_at:
                launch_id = kwargs["env"]["LEGION_LAUNCH_ID"]
                mode_text({"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch_id}, {"hook_event_name": "SessionStart", "session_id": THREAD})
                child = actual_popen([sys.executable, "-c", "from threading import Event; Event().wait(15)"], **kwargs)
                client_ready.set()
                return child
            code = (
                f"import time\nfrom pathlib import Path\npid_file = Path({str(listener_pid)!r})\n"
                "for _ in range(200):\n"
                "    if pid_file.exists():\n"
                "        break\n"
                "    time.sleep(0.05)\n"
                "else:\n"
                "    raise SystemExit('listener never restarted')\n"
            )
            return actual_popen([sys.executable, "-c", code], **kwargs)
        return actual_popen(words, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", start)
    monkeypatch.chdir(repo)
    try:
        assert run(["--home", str(home), "--guardian", "fixture", "--account", "codex-a"]) == 0
        assert len(listener_children) == (1 if stop_at else 2)
        assert stopped
        assert all(os.getpid() in registered for _, registered in stopped)
        assert all(worker != threading.get_ident() for worker, _ in stopped)
        assert all(child.poll() is not None for child in listener_children)  # wait-ok: listener shutdown waits for its child before the launch returns
        assert not listener_pid.exists()
        assert _stop_event.running(home) == []
        if stop_at:
            assert SessionStore(home).read(saved_launch(repo, home).id).conversations[0].thread == THREAD
            output = capsys.readouterr()
            assert output.err.splitlines() == ["starting overseer: codex-a, channel main", f"session {saved_launch(repo, home).id}", "checking: telegram menu", _launch.UPDATE_STOP]
            assert "launched " not in output.out
    finally:
        for child in listener_children:
            child.kill()
            child.wait(timeout=5)


@pytest.mark.parametrize("pid", [123, 456])
@pytest.mark.parametrize("stop_error", [None, PermissionError("access denied"), subprocess.TimeoutExpired("listener", 5)])
def test_listener_stops_only_owned_process_and_clears_only_its_pid(home: Path, pid: int, stop_error: Exception | None) -> None:
    home.mkdir(exist_ok=True)
    pid_file = home / "listener.pid"
    pid_file.write_text(str(pid), encoding="utf-8")
    events = []

    def kill() -> None:
        events.append("kill")
        if isinstance(stop_error, PermissionError):
            raise stop_error

    def wait(*, timeout: int) -> None:
        assert timeout == 5
        events.append("wait")
        if isinstance(stop_error, subprocess.TimeoutExpired):
            raise stop_error

    process = SimpleNamespace(pid=123, kill=kill, wait=wait)
    _receivers.stop_listener(cast(subprocess.Popen[bytes], process), pid_file, home)
    assert events == (["kill"] if isinstance(stop_error, PermissionError) else ["kill", "wait"])
    assert pid_file.exists() == (pid != process.pid)


@pytest.mark.integration
def test_listener_start_uses_direct_python_logs_and_repo(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = _launch_record.GuardianLaunch("codex", "codex-a", "a" * 32, "fixture", repo, "main", channel_kind="telegram")
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    calls = []

    def start(command: object, **kwargs: object) -> SimpleNamespace:
        calls.append((command, kwargs))
        return SimpleNamespace(pid=123)

    monkeypatch.setattr(subprocess, "Popen", start)
    assert _receivers.start_listener(launch, home, {"telegram": folder}, {}) is not None
    python = sys.executable
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        python = getattr(sys, "_base_executable", sys.executable)
        assert calls[0][1]["env"]["__PYVENV_LAUNCHER__"] == sys.executable
    assert calls[0][0] == [python, "-m", "legion.cli", "--home", str(home), "channel", "listen", "--channel", "main", "--repo", str(repo), "--launch", launch.launch_id]
    assert calls[0][1]["cwd"] == repo
    assert "creationflags" not in calls[0][1]
    assert calls[0][1]["stdin"] == subprocess.DEVNULL
    assert calls[0][1]["env"]["LEGION_LAUNCH_ID"] == launch.launch_id
    assert calls[0][1]["stdout"].name == str(folder / "listener.log")
    assert calls[0][1]["stderr"].name == str(folder / "listener.err")
    assert (folder / "listener.log").exists()
    assert (folder / "listener.err").exists()


# The overseer names the account and its home; no per-account launcher path is part of the launch.
@pytest.mark.integration
def test_overseer_launch_has_no_wrapper_path(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(home)
    launch = prepare_launch(LaunchRequest(repo, account=settings.agents[1].id, tool=settings.agents[1].tool, no_channel=True), GuardianChoice("fixture", "explicit"), Stores(home), settings)
    calls = fake_account(monkeypatch, code=0)
    assert _start.start_launch(launch, stores=Stores(home)) == 0
    assert calls[0][:4] == ("codex-a", ["start overseer"], home, repo)


@pytest.mark.integration
def test_python_module_listener_needs_no_uv(home: Path, repo: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "legion.cli", "--home", str(home), "channel", "listen", "--channel", "main", "--repo", str(repo), "--launch", "a" * 32],
        env={**os.environ, "PATH": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 5
    assert "does not own channel 'main'" in result.stderr
    assert not (home / ".legion/channels").exists()


def member_only(monkeypatch: pytest.MonkeyPatch, *tools: str) -> None:
    real = _overseer_eligibility.get_tool
    monkeypatch.setattr(_overseer_eligibility, "get_tool", lambda tool: real(tool).model_copy(update={"roles": ["member"]}) if tool in tools else real(tool))


REFUSAL = "Tool codex cannot oversee this repository. Choose an overseer account."


@pytest.mark.integration
def test_choices_offer_only_overseer_accounts(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    member_only(monkeypatch, "codex")
    with terminal_keys(monkeypatch, "\r\x1b[B\r") as screen:
        assert run(["--home", str(home), "--repo", str(repo)]) == 0
    assert "codex" not in screen.getvalue()
    assert launched[0][1].account == "copilot-a"


def test_channel_without_an_eligible_account_reports_error(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings = _settings_io.load(home)
    settings.agents = [agent for agent in settings.agents if agent.id == "copilot-a"]
    save_settings(home, settings)
    with terminal_keys(monkeypatch, "\r") as screen:
        assert run(["--home", str(home), "--repo", str(repo), "--channel", "main"]) == 1
    assert "Which Guardian?" in screen.getvalue()
    assert "Error: no account fits." in capsys.readouterr().err
    assert not launched


@pytest.mark.integration
@pytest.mark.parametrize("source", ["history", "remote"])
def test_automatic_selection_skips_an_ineligible_saved_account(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    if source == "remote":
        saved = json.loads(_home.settings_path(home).read_text(encoding="utf-8"))
        saved["workers"] = [{"id": "build-box", "identity": "5b1e" * 8}]
        saved["agents"] = [agent for agent in saved["agents"] if agent["tool"] != "codex"] + [{"id": "codex-a", "tool": "codex", "worker": "build-box"}]
        save_settings(home, PersonalisationSettings.model_validate(saved))
    else:
        member_only(monkeypatch, "codex")
    member_only(monkeypatch, "copilot")
    seed_session(home, repo, "codex-a", "thread")
    with terminal_keys(monkeypatch, "\r"):
        assert run(["--home", str(home), "--repo", str(repo)]) == 0
    assert launched[0][1].account == "claude-a"


@pytest.mark.integration
@pytest.mark.parametrize(("account", "tool"), [("codex-a", None), (None, "codex")])
def test_explicit_ineligible_tool_or_account_is_refused(
    home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, account: str | None, tool: str | None, capsys: pytest.CaptureFixture[str]
) -> None:
    member_only(monkeypatch, "codex")
    with terminal_keys(monkeypatch):
        assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", *(["--account", account] if account else []), *(["--tool", tool] if tool else [])]) == 1
    assert capsys.readouterr().err.splitlines()[-1] == f"Error: {REFUSAL}"
    assert not launched
    assert not SessionStore(home).sessions_folder().exists()


@pytest.mark.integration
@pytest.mark.usefixtures("launched")
@pytest.mark.parametrize("oversees", [True, False])
def test_fast_start_offers_pairing_only_when_its_tool_can_oversee(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], oversees: bool) -> None:
    save_settings(home, _settings_io.load(home).model_copy(update={"channels": []}))
    if not oversees:
        member_only(monkeypatch, "claude")
    with terminal_keys(monkeypatch, "\r\r", "1\n"):
        assert run(["--home", str(home), "--repo", str(repo)]) == 0
    assert ("Console only" in capsys.readouterr().out) is oversees


@pytest.mark.integration
def test_explicit_pairing_tool_without_the_role_is_refused(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    member_only(monkeypatch, "claude")
    with terminal_keys(monkeypatch):
        assert run(["--home", str(home), "--repo", str(repo), "--pair", "phone", "--tool", "claude"]) == 1
    assert "Tool claude cannot oversee this repository" in capsys.readouterr().err
    assert not launched


@pytest.mark.integration
def test_prepared_launch_checks_the_role_and_starts_the_admitted_account(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[object] = []
    monkeypatch.setattr(_start, "run_account", lambda account, *_args, **_kwargs: started.append(account) or 0)
    assert _start.start_launch(LaunchPlan(repo, account="claude-a", tool="claude", guardian="fixture", arguments=[]), stores=Stores(home)) == 0
    assert isinstance(started[0], Agent)
    calls = fake_account(monkeypatch, 0)
    member_only(monkeypatch, "codex")
    with pytest.raises(OverseerError, match="Tool codex cannot oversee this repository"):
        _start.start_launch(LaunchPlan(repo, account="codex-a", tool="codex", guardian="fixture", arguments=[]), stores=Stores(home))
    assert calls == []
