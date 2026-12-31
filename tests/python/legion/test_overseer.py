from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
import sysconfig
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import dispatch_fakes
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
    _validate,
)
from legion.core._launch_writer import publish_launch
from legion.core._place import find_place
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.hook._hook import mode_text
from legion.services import limits
from legion.services.accounts import _launch, _overseer_eligibility
from legion.services.context._context import required_reads
from legion.services.dispatch import _admit, _journal
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_delete import delete_guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch import _start
from legion.services.launch._plan import LaunchPlan, prepare_launch
from legion.services.launch._request import LaunchRequest
from legion.services.launch._session import prepare_continuation
from legion.services.repository import _repository
from legion.services.sessions._session import Session
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores
from legion.services.strategy import StrategyError, backlog_list
from settings_fakes import save_settings
from strategy_fixtures import write_strategy
from waiting import eventually

THREAD = "12345678-1234-1234-1234-123456789abc"
FIRST_SESSION = "\x1b[B" * 2  # From New session, past Continue on another account.


def test_guardian_without_duties_requires_a_terminal(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    folder = GuardianStore(home).guardian_profile("fixture").parent
    (folder / "guardian.json").unlink(missing_ok=True)
    scripted_input(monkeypatch, "", terminal=False)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "copilot-a"]) == 1
    assert "Run legion --guardian fixture in a terminal" in capsys.readouterr().err
    assert not (folder / "guardian.json").exists()


def test_launcher_lists_and_refuses_a_guardian_with_a_broken_record(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    record = GuardianStore(home).guardian_profile("fixture").with_name("guardian.json")
    record.write_text('{"name":"Fixture","duties":["developer"],}', encoding="utf-8")
    with terminal_keys(monkeypatch, "\r") as screen:
        assert run(["--home", str(home), "--repo", str(repo), "--account", "copilot-a"]) == 1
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
        assert run(["--home", str(home), "--repo", str(repo), "--account", "copilot-a"]) == 0
    assert "Guardian name" in screen.getvalue()
    assert "Press Enter to use Fixture." in screen.getvalue()
    assert json.loads(metadata.read_bytes()) == {"name": "Fixture", "duties": ["é" * 120]}
    assert profile.read_text(encoding="utf-8") == "# Fixture\n"
    assert profile.with_name("notes.md").read_text(encoding="utf-8") == ""
    assert _home.settings_path(home).read_bytes() == settings
    assert json.loads(recording_account.read_bytes())["receipt"]["guardian"] == "fixture"
    scripted_input(monkeypatch, "", terminal=False)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "copilot-a"]) == 0


@pytest.fixture
def home(tmp_path: Path) -> Path:
    home = tmp_path / "home"
    save_settings(
        home,
        PersonalisationSettings.model_validate(
            {
                "schemaVersion": 1,
                "agents": [{"id": f"{tool}-a", "tool": tool, "configDir": f"~/{tool}"} for tool in ("claude", "codex", "copilot")],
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


AccountCall = tuple[str, list[str], Path, Path, dict[str, str]]


# The in-place launch goes through legion's account launch; record what it was given.
def fake_account(monkeypatch: pytest.MonkeyPatch, code: int, fails: bool = False) -> list[AccountCall]:
    calls: list[AccountCall] = []

    def account(account: str | Agent, arguments: list[str], home: Path, *, cwd: Path, environment: dict[str, str], guardian: str, launch_id: str, **_kwargs: object) -> int:
        assert guardian
        assert len(launch_id) == 32
        calls.append((account.id if isinstance(account, Agent) else account, arguments, home, cwd, environment))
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


def use_account_script(home: Path, script: str) -> None:
    program = recording_cli(home.parent / "account-bin", home.parent / "unused.json")
    (program.parent / "record.py").write_text(script, encoding="utf-8")
    save_settings(
        home,
        PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [{"id": "copilot-a", "tool": "copilot", "configDir": "~/copilot", "command": str(program)}]}),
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

    assert run(["--home", str(linked_home), "--repo", str(repo), "--guardian", "fixture", "--account", "claude-a"]) == 0

    environment = json.loads(recording_account.read_bytes())["environment"]
    assert environment["LEGION_HOME"] == str(linked_home)
    assert environment["CLAUDE_CONFIG_DIR"] == str(linked_home / "claude")


@pytest.mark.integration
def test_continued_session_uses_its_repository(repo: Path, home: Path, recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    settings = _settings_io.load(home)
    settings.agents = settings.agents[:1]
    save_settings(home, settings)
    monkeypatch.chdir(repo)
    args = ["--home", str(home), "--guardian", "fixture"]
    with terminal_keys(monkeypatch):
        assert run([*args, "--argument=--verbose"]) == 0
    first = json.loads(recording_account.read_text(encoding="utf-8"))
    session = first["argv"][1]
    project = home / "claude/projects/project"
    project.mkdir(parents=True)
    (project / f"{session}.jsonl").touch()
    short_id = first["receipt"]["sessionId"]
    assert SessionStore(home).read(short_id).conversations[0].thread == session
    monkeypatch.chdir(repo.parent)
    assert run(["--home", str(home), "--session", short_id]) == 0
    record = json.loads(recording_account.read_text(encoding="utf-8"))
    assert record["receipt"]["repo"] == str(repo)
    assert record["cwd"] == str(repo)
    assert record["argv"][:4] == ["--resume", session, "--name", "fixture · my project"]
    assert "--verbose" not in record["argv"]
    assert record["receipt"]["sessionId"] == short_id
    assert "no longer available" not in capsys.readouterr().err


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
    words = ["--home", str(home), "--tool", "copilot"]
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
    with terminal_keys(monkeypatch, f"\r\x1b[B\r{name_input}\r\r\r\r") as screen:
        assert run(["--home", str(home)]) == 0
    output = capsys.readouterr()
    assert output.err.splitlines() == ["starting overseer: claude-a", f"session {SessionStore(home).list_sessions(pytest.fail)[0].id}"]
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

    assert run(["--home", str(home), "--guardian", "fixture", "--account", "copilot-a"]) == 0
    assert "starting overseer: copilot-a" in capsys.readouterr().err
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
        assert run(["--home", str(home), "--repo", str(repo), "--account", "copilot-a"]) == 0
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
            assert [str(session.latest.folder) for session in sessions if session.latest] == [root, root]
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
            item = write_strategy(repo, "backlog", "add", {"title": "Idea", "origin": "owner", "reason": "Later"}, intent="Record the idea", tags={}, home=home, caller=fixture_caller(home))
            entry = cast(dict[str, object], item["item"])
            seen = backlog_list(repo).tags
            write_strategy(repo, "backlog", "set", {**entry, "reason": "First edit"}, tags=seen, home=home, caller=fixture_caller(home))
            assert dispatch_fakes.reserve(home, "prior-run", repo=repo, account="removed-account", tool="codex", launch_id=first.launch_id)
            _journal.fail_unclaimed(home, "prior-run", "fixture failed before starting")

            monkeypatch.setenv(_launch_record.LAUNCH_ID, peer.launch_id)
            capsys.readouterr()
            with pytest.raises(StrategyError, match="changed since you read it"):
                write_strategy(repo, "backlog", "set", {**entry, "reason": "Stale edit"}, tags=seen, home=home, caller=fixture_caller(home))
            assert _admit.close_dispatch(Stores(home), "prior-run", fixture_caller(home)).splitlines()[0] == "closed: dispatch prior-run"
        sessions = SessionStore(home).list_sessions(pytest.fail)
        assert {session.guardian for session in sessions} == {"fixture", "second"}
        assert [str(session.latest.folder) for session in sessions if session.latest] == [root, root]
        assert _repository.require_guardian(repo, Stores(home), fixture_caller(home)).guardian == "second"


@pytest.fixture
def live_codex(repo: Path, home: Path, recording_account: Path) -> Iterator[tuple[LaunchPlan, Path]]:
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
    launch = LaunchPlan(repo, account="codex-a", tool="codex", arguments=[], guardian="fixture")
    # The launcher installs POSIX signal handlers on its main thread. The tests drive the listener themselves.
    launcher = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from legion.services.launch import _start\n"
        "from legion.services.stores import Stores\n"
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


@pytest.mark.integration
def test_running_session_reopens_the_same_conversation(
    repo: Path, home: Path, live_codex: tuple[LaunchPlan, Path], recording_account: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _launch_record.read_guardian_launch(home, live_codex[0].launch_id)
    assert first is not None
    codex_transcript(home, THREAD)
    recording_account.unlink()
    command = [sys.executable, "-m", "legion.cli", "--home", str(home), "--session", first.session_id]
    with subprocess.Popen(command, cwd=repo.parent, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
        second = None
        try:
            eventually(lambda: recording_account.exists() or process.poll() is not None, "second window to start or exit")
            assert process.poll() is None, process.stderr.read() if process.stderr else ""
            recorded = json.loads(recording_account.read_bytes())
            second = _launch_record.read_guardian_launch(home, recorded["receipt"]["launchId"])
            assert second is not None
            assert (second.session_id, second.repo) == (first.session_id, first.repo)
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
            assert len(SessionStore(home).list_sessions(pytest.fail)) == 1
        finally:
            if second is not None:
                (recording_account.parent / second.launch_id).touch()
            elif process.poll() is None:
                recording_account.with_name("release").touch()
            output, errors = process.communicate(timeout=20)
    assert process.returncode == 0, output + errors
    assert "resuming overseer: codex-a" in errors
    still_open = _launch_record.read_guardian_launch(home, first.launch_id)
    assert still_open is not None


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
            assert older.id == original.id
            assert [conversation.id for conversation in older.conversations] == [conversation.id for conversation in original.conversations]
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
    release = tmp_path / "release"
    use_account_script(home, "import time; from pathlib import Path\n" + f"while not Path({str(release)!r}).exists(): time.sleep(0.05)")
    first_launch = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=[], guardian="shared", profile="# First\n", identity=Guardian("shared", "First", ["developer"]))
    second_launch = LaunchPlan(other_repo, account="copilot-a", tool="copilot", arguments=[], guardian="shared", profile="# Second\n", identity=Guardian("shared", "Second", ["developer"]))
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
    use_account_script(home, "pass\n")
    with subprocess.Popen([sys.executable, "-c", "pass"]) as ended:
        assert ended.wait(timeout=20) == 0
    identifier = "a" * 32
    write_guardian_registration(home, repo, pid=ended.pid, tool="copilot", account="copilot-a", launch_id=identifier, guardian="fixture")
    note = _launch_record.launch_path(home, identifier)
    publish_launch(home, _launch_record.GuardianLaunch("copilot", "copilot-a", note.stem, guardian="fixture", repo=repo))
    launch = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=[], guardian="fixture")
    assert _start.start_launch(launch, stores=Stores(home)) == 0
    assert not note.exists()


@pytest.mark.integration
@pytest.mark.parametrize("words", [[], ["--repo", "."]])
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
def test_public_explicit_options_and_literal_arguments(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    literals = ["--model", "two words", "", "semi;literal", "quote'value", "< > | & ^ %"]
    words = ["--guardian", "fixture", "--account", "copilot-a", "--tool", "copilot", "--repo", str(repo), *[f"--argument={value}" for value in literals]]
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), *words]) == 0
    thread = saved_launch(repo, home).conversations[0].thread
    assert str(UUID(thread)) == thread
    assert calls[0][1] == [f"--session-id={thread}", "--name=fixture · my project", *literals, "--experimental", "-i", "start overseer"]


@pytest.mark.parametrize("start_at_home", [False, True])
def test_launch_and_continue_without_a_repository(home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], start_at_home: bool) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    folder = home if start_at_home else tmp_path / "empty"
    folder.mkdir(exist_ok=True)
    seed_guardian(home, "fixture", "# Fixture\n")
    calls = fake_account(monkeypatch, 0)
    options = ["--home", str(home)]
    before = sorted(folder.iterdir())

    assert run([*options, "--repo", str(folder), "--guardian", "fixture", "--account", "codex-a"]) == 0
    session = saved_launch(folder, home)
    assert run([*options, "--session", session.id]) == 0

    assert [call[3] for call in calls] == [folder, folder]
    assert sorted(folder.iterdir()) == before
    output = capsys.readouterr()
    assert "starting overseer: codex-a" in output.err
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

    assert run(["--home", str(home), "--repo", str(folder), "--guardian", "fixture", "--account", "codex-a"]) == 0
    session = saved_launch(folder, home)
    assert run(["--home", str(home), "--session", session.id]) == 0

    assert [call[3] for call in calls] == [folder, folder]
    assert list(folder.iterdir()) == []
    assert not (checkout / ".legion").exists()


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

    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "codex-a"]) == 0
    session = saved_launch(repo, home)
    assert run(["--home", str(home), "--session", session.id]) == 0
    assert [call[3] for call in calls] == [repo, repo]
    assert project.read_text(encoding="utf-8") == '{"schemaVersion":99}'


@pytest.mark.parametrize(("tool", "expected"), [("copilot", "copilot-a"), ("claude", "claude-a")])
def test_account_eligibility(home: Path, repo: Path, tool: str, expected: str) -> None:
    launch = prepare_launch(LaunchRequest(repo, tool=tool), GuardianChoice("fixture", "explicit"), Stores(home), _settings_io.load(home))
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
    ("options", "error"),
    [
        (["--account", "absent"], "unknown account 'absent'"),
        (["--account", "claude-a", "--tool", "codex"], "account 'claude-a' is a claude account, not codex"),
    ],
)
def test_explicit_invalid_account_refuses_before_launch(home: Path, repo: Path, capsys: pytest.CaptureFixture[str], options: list[str], error: str) -> None:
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


def test_continuation_refuses_an_unavailable_account(home: Path, repo: Path, launched: list, capsys: pytest.CaptureFixture[str]) -> None:
    session = SessionStore(home).create_session("fixture", "codex", "removed", repo / "missing")
    assert run(["--home", str(home), "--session", session.id]) == 1
    assert capsys.readouterr().err == f"Error: Account removed for session {session.id} is unavailable. Run `legion`, pick the session and choose an account.\n"
    assert SessionStore(home).list_sessions(pytest.fail) == [session]
    assert not launched


@pytest.mark.parametrize(("keys", "expected"), [(FIRST_SESSION + "\r", "codex-a"), (FIRST_SESSION + "a\r", "claude-a"), ("", "claude-a")])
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
        assert run([*argv, "--session", session.id, "--account", expected]) == 0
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
    assert run(["--home", str(home), "--session", session.id]) == 0
    assert calls[0][1][:2] == ["resume", THREAD]
    assert f"session {session.id} conversation record is unreadable" in capsys.readouterr().err


@pytest.mark.parametrize("problem", ["records", "link", "conversation-folder"])
def test_session_list_keeps_readable_records_with_damaged_neighbors(home: Path, repo: Path, problem: str) -> None:
    store = SessionStore(home)
    broken = store.create_session("fixture", "codex", "codex-a", repo)
    good = store.create_session("fixture", "codex", "codex-a", repo)
    broken_session = store.sessions_folder() / broken.id / "session.json"
    if problem == "link":
        saved = broken_session.parent.with_name("saved")
        broken_session.parent.rename(saved)
        make_link(broken_session.parent, saved)
        original = saved / "session.json"
    else:
        broken_session.write_bytes(b"{")
        original = broken_session
    original_bytes = original.read_bytes()
    extra = store.create_conversation(good.id, "codex", "codex-a", repo)
    broken_chat = store.sessions_folder() / good.id / "conversations" / f"{extra.id}.json"
    broken_chat.write_bytes(b"{")
    if problem == "conversation-folder":
        folder = broken_chat.parent
        folder.rename(folder.with_name("saved-conversations"))
        folder.write_bytes(b"unexpected file")

    warnings: list[str] = []
    [listed] = store.list_sessions(warnings.append)
    assert listed.id == good.id
    assert warnings == [f"session {broken.id} record is unreadable; check or restore {broken_session}"]
    if problem == "conversation-folder":
        assert listed.conversations == []
        assert listed.problems == [f"session {good.id} conversation folder is unreadable at {broken_chat.parent}"]
        assert broken_chat.parent.read_bytes() == b"unexpected file"
    else:
        assert [chat.id for chat in listed.conversations] == [good.conversations[0].id]
        assert listed.problems == [f"session {good.id} conversation record is unreadable; check or restore {broken_chat}"]
        assert broken_chat.read_bytes() == b"{"
    assert original.read_bytes() == original_bytes


@pytest.mark.parametrize("missing_account", [False, True])
def test_console_continues_the_session_on_another_account(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, missing_account: bool) -> None:
    settings = _settings_io.load(home)
    save_settings(home, settings)
    source = SessionStore(home).create_session("fixture", "codex", "removed" if missing_account else "codex-a", repo)
    SessionStore(home).save_conversation_thread(source.id, source.conversations[0].id, THREAD)
    SessionStore(home).save_handoff(source.id, "## Now\nReview the release.\n", tags=SessionStore(home).read_handoff(source.id).tags)
    calls = fake_account(monkeypatch, 0)
    monkeypatch.chdir(repo.parent)
    monkeypatch.setattr(limits, "limits", lambda *_args, **_kwargs: [])
    keys = FIRST_SESSION + ("\r\r" if missing_account else "a\r")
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
    launch = prepare_continuation(LaunchRequest(repo, account=agent.id, tool=agent.tool), short_id, stores)
    if fails:
        with pytest.raises(OSError, match="fixture failed"):
            _start.start_launch(launch, stores=stores)
        assert store.read(short_id) == before
    else:
        assert _start.start_launch(launch, stores=stores) == 0
        after = store.read(short_id)
        assert replace(after, conversations=[]) == before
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
    assert _start.start_launch(prepare_continuation(LaunchRequest(repo, account=agent.id, tool=agent.tool), session.id, Stores(home)), stores=Stores(home)) == 0
    assert calls[0][1][:2] == ["resume", THREAD]
    assert [item.id for item in store.read(session.id).conversations] == [session.conversations[0].id, other.id]


@pytest.mark.parametrize("arguments", [(), ("--model", "example")])
def test_continue_selects_the_named_session(home: Path, repo: Path, launched: list, arguments: tuple[str, ...]) -> None:
    seed_session(home, repo, "claude-a", THREAD)
    session = seed_session(home, repo, "codex-a", THREAD)
    other = repo.parent / "other"
    seed_session(home, other, "copilot-a", THREAD)
    seed_session(home, repo, "copilot-a", THREAD, guardian="second")
    codex_transcript(home, THREAD)
    assert run(["--home", str(home), "--session", session.id, *[f"--argument={value}" for value in arguments]]) == 0
    launch = launched[0][1]
    assert launch.session_id == session.id
    assert launch.arguments == list(arguments)
    assert launch.thread == THREAD


@pytest.mark.integration
def test_explicit_filters_start_fresh_and_keeps_the_subfolder(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_session(home, repo, "codex-a", THREAD)
    sub = repo / "src"
    sub.mkdir()
    with terminal_keys(monkeypatch, "\r"):
        assert run(["--home", str(home), "--repo", str(sub), "--tool", "claude"]) == 0
    assert launched[0][0] == sub.resolve()
    assert not launched[0][1].session_id
    assert launched[0][1].account == "claude-a"


@pytest.mark.parametrize("problem", ["missing record", "unreadable record"])
def test_lost_session_is_named_without_starting_another_one(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], problem: str) -> None:
    settings = _settings_io.load(home)
    settings.agents = [agent for agent in settings.agents if agent.id == "codex-a"]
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


@pytest.mark.parametrize("evidence", ["same", "missing", "different", "unknown"])
def test_copilot_overseer_session_arguments(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, evidence: str) -> None:
    if evidence in ("same", "different"):
        folder = home / "copilot/session-state" / (THREAD if evidence == "same" else "rival")
        folder.mkdir(parents=True)
        (folder / "workspace.yaml").write_text(f"name: {THREAD}\n", encoding="utf-8")
    session = seed_session(home, repo, "copilot-a", "" if evidence == "unknown" else THREAD)
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--session", session.id]) == 0
    [(account, arguments, _, _, _)] = calls
    assert account == "copilot-a"
    if evidence == "same":
        assert arguments == [f"--resume={THREAD}", "--experimental", "-i", "start overseer"]
    else:
        thread = SessionStore(home).read(session.id).conversations[0].thread
        assert thread != THREAD
        assert arguments == [f"--session-id={thread}", "--name=fixture · my project", "--experimental", "-i", "start overseer"]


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
        assert arguments == ["start overseer"]
        environment = {"LEGION_HOME": str(home), _launch_record.LAUNCH_ID: launch_id}
        before_start(environment)
        after_start()
        receipt = _launch_record.read_guardian_launch(home, launch_id)
        assert receipt is not None
        assert receipt.session_id == latest.id
        assert receipt.call_id in mode_text(environment, {"hook_event_name": "SessionStart", "source": "startup", "session_id": "fresh-thread"})
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    assert run(["--home", str(home), "--session", latest.id]) == 0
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
    args = ["--home", str(home), "--session", session.id]
    fake_account(monkeypatch, 0, fails=True)
    assert run(args) == 1
    assert store.read(session.id).conversations == session.conversations
    calls = fake_account(monkeypatch, 0)
    assert run(args) == 0
    [conversation] = store.read(session.id).conversations
    assert conversation.id == session.conversations[0].id
    assert calls[0][1] == ["--session-id", conversation.thread, "--name", "fixture · my project", "start overseer"]
    assert conversation.thread
    assert conversation.thread != THREAD


def test_explicit_start_leaves_the_previous_session(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    seed_session(home, repo, "codex-a", THREAD)
    codex_transcript(home, THREAD)
    with terminal_keys(monkeypatch, "\r\r"):
        assert run(["--home", str(home), "--repo", str(repo)]) == 0
    assert not launched[0][1].session_id


@pytest.mark.parametrize("name", ["sessions", "archived_sessions"])
def test_codex_reopens_conversation_from_linked_folder(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    folder = home / "transcripts"
    transcript = folder / "2026/01/01" / f"rollout-fixture-{THREAD}.jsonl"
    transcript.parent.mkdir(parents=True)
    transcript.touch()
    link = home / "codex" / name
    link.parent.mkdir(exist_ok=True)
    make_link(link, folder)
    session = seed_session(home, repo, "codex-a", THREAD)
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--session", session.id]) == 0
    assert calls[0][1] == ["resume", THREAD, "start overseer"]


@pytest.mark.integration
@pytest.mark.parametrize(
    ("tool", "prefix", "suffix"),
    [
        ("claude", ["--resume", THREAD, "--name", "fixture · my project"], []),
        ("codex", ["resume", THREAD], []),
        ("copilot", [f"--resume={THREAD}"], ["--experimental", "-i"]),
    ],
)
def test_overseer_script_supplies_the_full_command(home: Path, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, prefix: list[str], suffix: list[str]) -> None:
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    shutil.copyfile(_validate.PLUGIN_ROOT / "tools.json", plugin / "tools.json")
    path = plugin / "skills" / f"legion-{tool}" / "tool.json"
    descriptor = json.loads(path.read_bytes())
    descriptor["overseer"]["script"] = "window.py"
    path.write_text(json.dumps(descriptor), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", plugin)
    shutil.copyfile(path.with_name("overseer.py"), path.with_name("window.py"))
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
    save_settings(home, settings)
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--session", session.id, "--argument=--model", "--argument=two words", "--argument="]) == 0
    assert calls[0][1] == [*prefix, "--model", "two words", "", *suffix, "start overseer"]


@pytest.mark.parametrize("continued", [False, True])
def test_overseer_script_refusal_leaves_no_saved_changes(home: Path, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], continued: bool) -> None:
    plugin = tmp_path / "plugin"
    shutil.copytree(_validate.PLUGIN_ROOT / "skills", plugin / "skills")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", plugin)
    (plugin / "skills/legion-claude/overseer.py").write_text('import sys\nsys.exit("window refused\\nsecond line")\n', encoding="utf-8")
    calls = fake_account(monkeypatch, 0)
    args = ["--home", str(home)]
    if continued:
        session = seed_session(home, repo, "claude-a", THREAD)
        args.extend(["--session", session.id])
    else:
        args.extend(["--repo", str(repo), "--guardian", "fixture", "--account", "claude-a"])
    before = {path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()}
    assert run(args) == 1
    assert capsys.readouterr().err.splitlines() == ["Error: claude plan failed: window refused"]
    assert not calls
    assert {path.relative_to(home): path.read_bytes() for path in home.rglob("*") if path.is_file()} == before
    if not continued:
        launch = LaunchPlan(repo, "claude-a", [], "new", "claude", profile="# New\n", identity=Guardian("new", "New", ["developer"]))
        with pytest.raises(ValueError, match="claude plan failed: window refused"):
            _start.start_launch(launch, stores=Stores(home))
        assert not GuardianStore(home).guardian_profile("new").parent.exists()


def test_explicit_start_creates_another_session_on_the_same_account(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    previous = seed_session(home, repo, "codex-a", THREAD)
    codex_transcript(home, THREAD)
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "codex-a"]) == 0
    new, old = SessionStore(home).list_sessions(pytest.fail)
    assert old == previous
    assert new.id != old.id
    assert calls[0][1] == ["start overseer"]


@pytest.mark.parametrize("tool", ["claude", "codex", "copilot"])
def test_restart_reuses_the_latest_observed_conversation(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, tool: str) -> None:
    different = "22222222-2222-2222-2222-222222222222"
    settings = _settings_io.load(home)
    settings.agents = [agent for agent in settings.agents if agent.tool == tool]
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
        assert run(["--home", str(home), "--repo", str(repo)]) == 0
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
    save_settings(home, settings)
    codes = iter([5, 0])
    arguments: list[list[str]] = []

    def account(_account: str, words: list[str], *_args: object, after_start: Callable[[], None], **_options: object) -> int:
        after_start()
        arguments.append(words)
        return next(codes)

    monkeypatch.chdir(repo)
    monkeypatch.setattr(_start, "run_account", account)
    assert run(["--home", str(home), "--guardian", "fixture", "--account", "codex-a"]) == 5
    assert SessionStore(home).read(saved_launch(repo, home).id).conversations[0].thread == ""
    with terminal_keys(monkeypatch, "\r\r\r", "1\n"):
        assert run(["--home", str(home)]) == 0
    assert arguments == [["start overseer"], ["start overseer"]]


def test_new_claude_window_uses_the_guardian_and_folder(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_account(monkeypatch, 0)
    assert run(["--home", str(home), "--repo", str(repo), "--guardian", "fixture", "--account", "claude-a"]) == 0
    thread = saved_launch(repo, home).conversations[0].thread
    assert str(UUID(thread)) == thread
    assert calls[0][1] == ["--session-id", thread, "--name", "fixture · my project", "start overseer"]


@pytest.mark.integration
@pytest.mark.parametrize(("tool", "foundry"), [("copilot", False), ("claude", True), ("codex", True), ("copilot", True)])
def test_unsupported_tool_and_foundry_never_connect(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, tool: str, foundry: bool) -> None:
    account = f"{tool}-a"
    if foundry:
        path = _home.settings_path(home)
        data = json.loads(path.read_text(encoding="utf-8"))
        agent = next(item for item in data["agents"] if item["id"] == account)
        agent["provider"] = {"kind": "foundry", "endpoint": "https://example.invalid", "default": "a", "deployments": [{"name": "a"}]}
        path.write_text(json.dumps(data), encoding="utf-8")
    calls = fake_account(monkeypatch, 0)
    monkeypatch.chdir(repo)
    assert run(["--home", str(home), "--guardian", "fixture", "--account", account, "--argument=--model", "--argument=two words"]) == 0
    thread = saved_launch(repo, home).conversations[0].thread
    owner_words = ["--model", "two words"]
    expected = {
        "claude": ["--session-id", thread, "--name", "fixture · my project", *owner_words],
        "codex": owner_words,
        "copilot": [f"--session-id={thread}", "--name=fixture · my project", *owner_words, "--experimental", "-i"],
    }
    assert calls[0][1] == [*expected[tool], "start overseer"]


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
    [(_account, _arguments, child_home, child_cwd, environment)] = accounts
    assert not any(name in environment for name in markers)
    assert environment["CLAUDE_CODE_FIXTURE"] == "x"
    assert environment["PATH"] == owner_bin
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
    launch = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=[], guardian="fixture")
    if started:
        assert _start.start_launch(launch, stores=Stores(home)) == 9
        assert str(UUID(saved_launch(repo, home).conversations[0].thread))
    else:
        with pytest.raises(OSError, match="fixture could not start"):
            _start.start_launch(launch, stores=Stores(home))
        assert SessionStore(home).list_sessions(pytest.fail) == []
        assert not any(SessionStore(home).sessions_folder().iterdir())
    assert not launch.session_id
    assert not launch.conversation_id


def test_failed_first_start_keeps_a_session_used_by_another_launch(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    first = LaunchPlan(repo, account="copilot-a", tool="copilot", arguments=[], guardian="fixture")
    threads: list[str] = []

    def account(*_args: object, launch_id: str, after_start: Callable[[], None], **_options: object) -> int:
        if launch_id == first.launch_id:
            session = saved_launch(repo, home)
            thread = session.conversations[0].thread
            assert str(UUID(thread)) == thread
            threads.append(thread)
            (home / "copilot/session-state" / thread).mkdir(parents=True)
            continuation = prepare_continuation(LaunchRequest(repo), session.id, Stores(home))
            assert _start.start_launch(continuation, stores=Stores(home)) == 0
            raise OSError("fixture could not start the first tool")
        after_start()
        return 0

    monkeypatch.setattr(_start, "run_account", account)
    with pytest.raises(OSError, match="fixture could not start the first tool"):
        _start.start_launch(first, stores=Stores(home))
    [session] = SessionStore(home).list_sessions(pytest.fail)
    assert [session.conversations[0].thread] == threads


@pytest.mark.integration
def test_continuation_uses_current_folder_when_repository_is_replaced(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = seed_session(home, repo, "codex-a", THREAD)
    destination = repo.with_name("moved")
    repo.rename(destination)
    make_link(repo, destination)

    calls = fake_account(monkeypatch, 0)
    assert _start.start_launch(prepare_continuation(LaunchRequest(repo.parent), session.id, Stores(home)), stores=Stores(home)) == 0
    assert calls[0][3] == repo.parent


def test_continuation_refusal_explains_a_missing_guardian(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session = seed_session(home, repo, "codex-a", THREAD, guardian="gone")
    codex_transcript(home, THREAD)
    with terminal_keys(monkeypatch, FIRST_SESSION + "\r\x1b\r", columns=160, rows=28) as screen:
        assert run(["--home", str(home)]) == 0
    assert "is missing, so restore the Guardian or choose New session" in screen.getvalue()
    assert f"❯ {session.id}" in screen.getvalue()


def test_error_after_the_tool_starts_does_not_reopen_the_page(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    write_saved_launch(repo, home)
    monkeypatch.chdir(repo)

    def account(*_args: object, after_start: Callable[[], None], **_kwargs: object) -> int:
        assert "\x1b[?1049l" in screen.getvalue()
        after_start()
        raise OSError("fixture cleanup failed")

    monkeypatch.setattr(_start, "run_account", account)
    with terminal_keys(monkeypatch, FIRST_SESSION + "\r\x1b\r") as screen:
        assert run(["--home", str(home)]) == 1
    assert "fixture cleanup failed" in capsys.readouterr().err
    assert "Leave Legion?" not in screen.getvalue()


@pytest.mark.integration
def test_same_terminal_keeps_real_terminal_type(repo: Path, home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TERM", "tmux-256color")
    launch = LaunchPlan(repo, account="copilot-a", tool="copilot", guardian="fixture", arguments=["x"])
    accounts = fake_account(monkeypatch, 0)
    assert _start.start_launch(launch, stores=Stores(home)) == 0
    [(_account, _arguments, _home_folder, _cwd, environment)] = accounts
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
    launch = prepare_launch(LaunchRequest(repo, account=agent.id, tool=agent.tool, arguments=["--model", "two words"]), GuardianChoice("fixture", "explicit"), Stores(home), settings)
    bin_folder = home.parent / "limit-bin"
    bin_folder.mkdir()
    log_folder = home.parent / "limit-logs"
    log_folder.mkdir()
    for configured in settings.agents:
        write_executable(bin_folder, configured.tool, {"LEGION_FAKE_LOG": str(log_folder)})
    calls: list[Any] = []

    def account(account: Any, arguments: list[str], home_folder: Path, *, cwd: Path, environment: dict[str, str], guardian: str, launch_id: str, **_kwargs: object) -> int:
        assert guardian
        assert len(launch_id) == 32
        calls.append(account.id if isinstance(account, Agent) else account)
        assert (calls[-1], home_folder, cwd) == (agent.id, _home.full_path(home), repo)
        words = ["--model", "two words"]
        if tool == "claude":
            assert str(UUID(arguments[1])) == arguments[1]
            words = ["--session-id", arguments[1], "--name", "fixture · my project", *words]
        elif tool == "copilot":
            thread = arguments[0].partition("=")[2]
            assert str(UUID(thread)) == thread
            words = [f"--session-id={thread}", "--name=fixture · my project", *words, "--experimental", "-i"]
        assert arguments == [*words, "start overseer"]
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


# The overseer names the account and its home; no per-account launcher path is part of the launch.
@pytest.mark.integration
def test_overseer_launch_has_no_wrapper_path(home: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings_io.load(home)
    launch = prepare_launch(LaunchRequest(repo, account=settings.agents[1].id, tool=settings.agents[1].tool), GuardianChoice("fixture", "explicit"), Stores(home), settings)
    calls = fake_account(monkeypatch, code=0)
    assert _start.start_launch(launch, stores=Stores(home)) == 0
    assert calls[0][:4] == ("codex-a", ["start overseer"], home, repo)


def member_only(monkeypatch: pytest.MonkeyPatch, *tools: str) -> None:
    real = _overseer_eligibility.get_tool
    monkeypatch.setattr(_overseer_eligibility, "get_tool", lambda tool: real(tool).model_copy(update={"overseer": None}) if tool in tools else real(tool))


REFUSAL = "Tool codex cannot oversee this repository. Choose an overseer account."


@pytest.mark.integration
def test_choices_offer_only_overseer_accounts(home: Path, repo: Path, launched: list, monkeypatch: pytest.MonkeyPatch) -> None:
    member_only(monkeypatch, "codex")
    with terminal_keys(monkeypatch, "\r\x1b[B\r") as screen:
        assert run(["--home", str(home), "--repo", str(repo)]) == 0
    assert "codex" not in screen.getvalue()
    assert launched[0][1].account == "copilot-a"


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
