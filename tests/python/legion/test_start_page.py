import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import StringIO
from pathlib import Path
from threading import Event, Lock
from typing import cast

import pytest
from cli_runner import run, terminal
from click import Abort
from legion.cli._launch_refused import LaunchRefused
from legion.cli._start_page import start_page
from legion.console import (
    Action,
    Cell,
    DangerBox,
    Lines,
    Renderer,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._home import settings_path
from legion.core._launch_record import (
    LAUNCH_ID,
    launch_path,
    publish_launch,
    read_guardian_launch,
)
from legion.core._settings_models import Agent
from legion.services import limits, status
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.repository._repository import RepositoryError
from legion.services.sessions._session_store import SessionStore
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from waiting import eventually


def test_start_page_can_be_left_without_an_account_or_repository(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    monkeypatch.chdir(tmp_path)
    with terminal(monkeypatch, "\x1b\x1b\x1b[A\r", rows=24) as screen:
        assert run(["--home", str(home)]) == 0
    output = screen.getvalue()
    assert "❯ + New session" in output
    assert "◆ L E G I O N" in output
    assert "No sessions yet." in output
    for label in ("Guardians", "Limits", "Status", "Leave Legion?", "Exit"):
        assert label in output
    assert not home.exists()


def test_selecting_a_session_with_no_account_explains_how_to_copy(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review the work."]), "# River")
    session = SessionStore(tmp_path).create_session("river", "codex", "", tmp_path, open_chat=True)
    assert run(["--home", str(tmp_path), "--session", session.id]) == 1
    assert "Run `legion`, pick the session and choose an account. It continues from a copy of the handoff." in capsys.readouterr().err


def test_start_page_keeps_sessions_visible_with_many_read_warnings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for index in range(12):
        folder = SessionStore(tmp_path).sessions_folder() / f"{index:04x}"
        folder.mkdir(parents=True)
        (folder / "session.json").write_text("{", encoding="utf-8")
    session = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)

    assert run(["--home", str(tmp_path), "session", "list"]) == 0
    warnings = capsys.readouterr().err.splitlines()
    assert len(warnings) == 12

    with terminal(monkeypatch, "\x1b[A\r", columns=100, rows=24) as screen:
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=lambda _: 0, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)) == 0
    output = screen.getvalue()
    for label in ("Sessions", session.id, "Legion views", "Exit"):
        assert label in output
    assert warnings[0].split(";", 1)[0] in output
    assert all(warning.split(";", 1)[0] not in output for warning in warnings[1:])
    assert "11 more: legion session list" in output


@pytest.mark.parametrize("width", [100, 40])
def test_show_all_uses_shared_rows_and_width_rules(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, width: int) -> None:
    ids = []
    for index in range(6):
        entry = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path / f"repo-{index}")
        SessionStore(tmp_path).edit_session(entry.id, lambda session, number=index: replace(session, title=f"Sample work {number}", pinned=number == 0))
        ids.append(entry.id)
    argv = ["--home", str(tmp_path)]
    with terminal(monkeypatch, "\x1b[A\r", columns=width, rows=60) as recent:
        assert run(argv) == 0
    output = recent.getvalue()
    assert "Show all" in output
    assert output.index(ids[0]) < output.index(ids[-1])
    assert ids[1] not in output
    if width == 100:
        assert "Last activity" in output
    else:
        assert f"{ids[0]} •" in output
    assert "Sample work 0" in output

    with terminal(monkeypatch, None, columns=width, rows=60) as full, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def open_all() -> None:
            try:
                eventually(lambda: "Show all" in full.getvalue(), "Start shows the recent rows", timeout=5)
                pipe.send_text("\x1b[B" * 6 + "\r")
                eventually(lambda: "All sessions" in full.getvalue() and ids[1] in full.getvalue(), "All sessions includes the older row", timeout=5)
            finally:
                pipe.send_text("\x1b" + "\x1b[A" * 7 + "\r")

        driving = driver.submit(open_all)
        assert run(argv) == 0
        driving.result()


def test_missing_folder_keeps_selection_and_explains_retry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path / "missing")
    with terminal(monkeypatch, "\x1b[B\r\x1b\r", rows=24) as screen:
        assert run(["--home", str(tmp_path)]) == 0
    output = screen.getvalue()
    assert output.count(f"❯ {session.id}") >= 2
    assert f"The folder for session {session.id} is unavailable" in output
    assert "restore its original folder." in output


def test_enter_selects_a_session_and_shows_activity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    launch_id = "1" * 32
    selected = []

    def launch(session_id: str | None) -> int:
        selected.append(session_id)
        return 0

    publish_launch(launch_path(tmp_path, launch_id), session.tool, session.account, guardian=session.guardian, repo=tmp_path, channel="", session_id=session.id)
    with terminal(monkeypatch, "\x1b[B\r", rows=24) as screen:
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=launch, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)) == 0
    assert "active just now" in screen.getvalue()
    assert selected == [session.id]


@pytest.mark.parametrize("refused", [False, True])
@pytest.mark.parametrize("missing_account", [False, True])
def test_failed_copy_returns_to_the_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, refused: bool, missing_account: bool) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    saved = SessionStore(tmp_path).read_session(source.id)
    account = {"id": "claude-a", "tool": "claude", "configDir": str(tmp_path / "claude")}
    settings = settings_path(tmp_path)
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"schemaVersion": 1, "agents": [account], "channels": []}), encoding="utf-8")
    launches = []

    def launch(session_id: str | None) -> int | None:
        launches.append(session_id)
        if missing_account and len(launches) == 1:
            assert session_id == source.id
            raise LaunchRefused("Account is gone.", accounts=[Agent.model_validate(account)])
        if len(launches) == (2 if missing_account else 1):
            assert session_id is not None
            assert session_id != source.id
            if refused:
                raise LaunchRefused("Could not start Claude.")
            return None
        return 0

    keys = "\x1b[B\r\r\r" if missing_account else "\x1b[B\x1b[B\r\r\x1b\r\r\r"
    with terminal(monkeypatch, keys, rows=30) as screen:
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=launch, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)) == 0
    assert len(launches) == (3 if missing_account else 2)
    assert launches[-1] == source.id
    assert SessionStore(tmp_path).read_session(source.id) == saved
    assert launches[-2] is not None
    assert list((SessionStore(tmp_path).sessions_folder() / launches[-2]).iterdir()) == []
    if refused:
        assert "Could not start Claude." in screen.getvalue()


def test_interrupted_copy_leaves_only_the_source(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    account = Agent.model_validate({"id": "claude-a", "tool": "claude", "configDir": str(tmp_path / "claude")})

    def launch(session_id: str | None) -> int | None:
        if session_id == source.id:
            raise LaunchRefused("Account is gone.", accounts=[account])
        raise Abort

    with terminal(monkeypatch, "\x1b[B\r\r", rows=30), pytest.raises(Abort):
        start_page(tmp_path, tmp_path, "legion", no_color=True, launch=launch, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
    assert [session.id for session in SessionStore(tmp_path).list_sessions(pytest.fail)] == [source.id]


@pytest.mark.parametrize("width", [24, 80])
def test_danger_box_lists_each_link_on_its_own_line(width: int) -> None:
    box = DangerBox("Delete this Guardian?", {"Guardian": "River"}, "This cannot be undone.", "delete", "Will also be deleted", {"Links": Cell("One / outside", below=[Cell("Two / reviews")])})
    output = StringIO()
    Renderer(width=width).write(View([box]), output)
    rows = output.getvalue().splitlines()
    [first] = [row for row in rows if "One / outside" in row]
    [second] = [row for row in rows if "Two / reviews" in row]
    assert rows.index(first) < rows.index(second)
    assert output.getvalue().count("Links") == 1


def test_delete_selects_the_next_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    next_row = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    deleted = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)

    def launch(session_id: str | None) -> int:
        assert session_id == next_row.id
        return 0

    with terminal(monkeypatch, "\x1b[B\x1b[Bxyes\r\r", rows=30):
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=launch, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)) == 0
    assert list((SessionStore(tmp_path).sessions_folder() / deleted.id).iterdir()) == []


@pytest.mark.parametrize(("keys", "pinned"), [("p", True), ("pp", False)])
def test_pin_keeps_the_selected_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keys: str, pinned: bool) -> None:
    first = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    other = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    SessionStore(tmp_path).edit_session(other.id, lambda session: replace(session, pinned=True))
    selected = []

    def launch(session_id: str | None) -> int:
        selected.append(session_id)
        return 0

    with terminal(monkeypatch, "prx\x1b[B\x1b[B" + keys + "\r", rows=24, columns=100) as screen:
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=launch, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)) == 0
    assert "[P] Unpin" in screen.getvalue()
    assert selected == [first.id]
    assert SessionStore(tmp_path).read_session(first.id).pinned == pinned


@pytest.mark.parametrize(("keys", "expected"), [("r\x1b", "Old title"), ("r updated\r", "Old title updated")])
def test_rename_prefills_the_title_and_esc_cancels(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keys: str, expected: str) -> None:
    entry = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    SessionStore(tmp_path).edit_session(entry.id, lambda session: replace(session, title="Old title"))
    with terminal(monkeypatch, "\x1b[B" + keys + "\x1b[A\x1b[A\r", rows=24) as screen:
        assert (
            start_page(tmp_path, tmp_path, "legion", no_color=True, launch=lambda _: pytest.fail("unexpected launch"), guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
            == 0
        )
    assert "Rename session" in screen.getvalue()
    assert "Old title" in screen.getvalue()
    assert SessionStore(tmp_path).read_session(entry.id).title == expected


@pytest.mark.parametrize("answer", ["\x1b", "no\r", "YES\r", " yes\r", "yes\r"])
def test_delete_asks_about_the_selected_session_and_leaves_its_launch_alone(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, answer: str) -> None:
    entry = SessionStore(tmp_path).create_session("river", "fixture", "sample", tmp_path)
    SessionStore(tmp_path).edit_session(entry.id, lambda session: replace(session, title="A long session title with several words to wrap"))
    SessionStore(tmp_path).save_handoff(entry.id, "## Now\nSome work.\n", tags=SessionStore(tmp_path).read_handoff(entry.id).tags)
    SessionStore(tmp_path).save_thread(entry.id, "example-conversation")
    launch_id = "1" * 32
    publish_launch(launch_path(tmp_path, launch_id), entry.tool, entry.account, guardian=entry.guardian, repo=tmp_path, channel="", session_id=entry.id)
    environment = {LAUNCH_ID: launch_id}
    assert GuardianCaller(tmp_path, environment, session_store=SessionStore(tmp_path)).find() is not None

    exits = "\x1b[A" if answer == "yes\r" else "\x1b[A\x1b[A"
    with terminal(monkeypatch, "\x1b[Bx" + answer + exits + "\r", columns=34, rows=30) as screen:
        assert (
            start_page(tmp_path, tmp_path, "legion", no_color=True, launch=lambda _: pytest.fail("unexpected launch"), guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
            == 0
        )
    for label in ("Delete this session?", "Title", "several words", "Guardian", "river", "Last activity", "This cannot be undone.", "Type yes to delete:"):
        assert label in screen.getvalue()
    assert read_guardian_launch(tmp_path, launch_id) is not None
    folder = SessionStore(tmp_path).sessions_folder() / entry.id
    if answer == "yes\r":
        assert list(folder.iterdir()) == []
        with pytest.raises(ValueError, match=f"Session {entry.id} was removed"):
            GuardianCaller(tmp_path, environment, session_store=SessionStore(tmp_path)).find()
        SessionStore(tmp_path).save_thread(entry.id, "another-conversation")
        assert list(folder.iterdir()) == []
    else:
        assert SessionStore(tmp_path).read_session(entry.id).id == entry.id
        assert SessionStore(tmp_path).read_handoff(entry.id).state == "ok"


def test_back_leaves_limits_while_its_read_is_blocked(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    started = Event()
    release = Event()
    finished = Event()

    def accounts(_home: Path | None) -> list[Agent]:
        started.set()
        release.wait()
        finished.set()
        return []

    monkeypatch.setattr(limits, "configured_accounts", accounts)
    try:
        with terminal(monkeypatch, "\x1b[B\x1b[B\r\x1b\x1b[B\x1b[B\r") as screen:
            assert run(["--home", str(tmp_path)]) == 0
        eventually(started.is_set, "limits read started")
        assert not finished.is_set()
        assert "Loading…" in screen.getvalue()
        assert "Limits ─" in screen.getvalue()
    finally:
        release.set()
    eventually(finished.is_set, "limits read finished")


def test_start_page_shows_names_and_refreshes_after_the_status_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    GuardianStore(home).create_guardian(Guardian("river", "River", ["Review changes"]), "# River")
    report = status.status(tmp_path, home, guardian_store=GuardianStore(home), session_store=SessionStore(home)).model_copy(
        update={"problems": [{"problem": "Worker needs an update", "fix": "Deploy the worker"}]}
    )
    started = Event()
    release = Event()
    reading = Lock()
    overlaps = []

    def read(*_args: object, check_uv: bool = True, **_options: object) -> status.StatusReport:
        if not check_uv:
            if not reading.acquire(blocking=False):
                overlaps.append("status")
                return report
            started.set()
            release.wait()
            reading.release()
        return report

    monkeypatch.setattr(status, "status", read)
    with terminal(monkeypatch, None, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def check() -> None:
            try:
                eventually(started.is_set, "status read started", timeout=5)
                eventually(lambda: "River" in screen.getvalue(), "Guardian name appeared while status waits", timeout=5)
                assert "1 problem" not in screen.getvalue()
                pipe.send_text("\x1b[B\r")
                eventually(lambda: "Guardians ─" in screen.getvalue(), "Guardians report opened", timeout=5)
                pipe.send_text("\x1b")
                eventually(lambda: screen.getvalue().count("Legion views ─") >= 2, "start page reopened", timeout=5)
                release.set()
                eventually(lambda: "1 problem" in screen.getvalue(), "problem count appeared", timeout=5)
                assert overlaps == []
            finally:
                release.set()
                pipe.send_text("\x1b[A\x1b[A\r\x03")

        checking = driver.submit(check)
        assert start_page(tmp_path, home, "legion", no_color=True, launch=lambda _: 0, guardian_store=GuardianStore(home), session_store=SessionStore(home)) == 0
        checking.result()


def test_unreadable_status_counts_as_a_problem(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def read(*_args: object, **_kwargs: object) -> status.StatusReport:
        raise RepositoryError("status is unreadable")

    monkeypatch.setattr(status, "status", read)
    with terminal(monkeypatch, None) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def exit_after_count() -> None:
            try:
                eventually(lambda: "1 problem" in screen.getvalue(), "problem beside Status", timeout=5)
            finally:
                pipe.send_text("\x1b[A\r")

        checking = driver.submit(exit_after_count)
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=lambda _: 0, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)) == 0
        checking.result()


def test_failed_preview_keeps_the_start_page_usable(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    failed = Event()

    def read(*_args: object, **_kwargs: object) -> status.StatusReport:
        failed.set()
        raise RuntimeError("preview read failed")

    monkeypatch.setattr(status, "status", read)
    with terminal(monkeypatch, None) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def exit_after_failure() -> None:
            try:
                eventually(failed.is_set, "preview attempted", timeout=5)
            finally:
                pipe.send_text("\x1b[A\r")

        checking = driver.submit(exit_after_failure)
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=lambda _: 0, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)) == 0
        checking.result()

    assert "Legion views" in screen.getvalue()
    assert "preview read failed" not in screen.getvalue()
    assert capsys.readouterr().err == ""


def test_report_scrolls_on_the_first_down_press(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, None, rows=15) as screen, ThreadPoolExecutor(max_workers=1) as keys:
        pipe = cast(PipeInput, get_app_session().input)

        def move() -> None:
            try:
                eventually(lambda: "I" * 12 in screen.getvalue(), "first report screen", timeout=5)
                assert "J" * 12 not in screen.getvalue()
                pipe.send_text("\x1b[B")
                eventually(lambda: "J" * 12 in screen.getvalue(), "new line after one Down", timeout=5)
            finally:
                pipe.send_text("\r")

        driving = keys.submit(move)
        Page(View([Section("Report")])).show(lambda: View([Lines([chr(65 + n % 26) * 12 for n in range(60)])]))
        driving.result()


def test_report_error_leaves_the_page_once(monkeypatch: pytest.MonkeyPatch) -> None:
    def report() -> View:
        raise ValueError("fixture report failed")

    with terminal(monkeypatch, None) as screen, pytest.raises(ValueError, match="fixture report failed"):
        Page(View([Section("Report")])).show(report)
    assert screen.getvalue().count("\x1b[?1049l") == 1


def test_start_page_opens_the_status_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    SessionStore(home).create_session("river", "fixture", "sample", tmp_path)
    before = {p.relative_to(home): p.read_bytes() if p.is_file() else None for p in home.rglob("*")}
    monkeypatch.chdir(tmp_path)
    with terminal(monkeypatch, None, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def visit() -> None:
            try:
                eventually(lambda: "❯ + New session" in screen.getvalue(), "start page", timeout=5)
                pipe.send_text("\x1b[B" * 5 + "\r")
                eventually(lambda: "Next: add your first account" in screen.getvalue(), "finished report", timeout=5)
            finally:
                pipe.send_text("\r\x1b\r\x03")

        driving = driver.submit(visit)
        assert run(["--home", str(home)]) == 0
        driving.result()
    assert {p.relative_to(home): p.read_bytes() if p.is_file() else None for p in home.rglob("*")} == before


def test_first_session_restores_the_headings_after_scrolling(monkeypatch: pytest.MonkeyPatch) -> None:
    actions = [Action(str(index), Cell(f"{index:04d}"), lambda index=index: str(index), [Cell(chr(65 + index) * 12)]) for index in range(15)]
    page = Page(View([Section("All sessions")]), [ActionGroup(actions, "Sessions", ["ID", "Title"])])
    with terminal(monkeypatch, None, rows=12) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def scroll() -> None:
            try:
                eventually(lambda: "ID    Title" in screen.getvalue(), "column headings", timeout=5)
                pipe.send_text("\x1b[B" * 14)
                eventually(lambda: "O" * 12 in screen.getvalue(), "last session", timeout=5)
                start = len(screen.getvalue())
                pipe.send_text("\x1b[A" * 14)
                eventually(lambda: "Sessions" in screen.getvalue()[start:] and "Title" in screen.getvalue()[start:], "restored column headings", timeout=5)
            finally:
                pipe.send_text("\r")

        driving = driver.submit(scroll)
        action = page.choose(first=False)
        assert action is not None
        assert action() == "0"
        driving.result()


def test_status_command_and_page_show_the_same_warning_before_the_report(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    warning = "The activity record could not be read."
    report = status.status(tmp_path, tmp_path, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).model_copy(update={"warnings": [warning]})
    monkeypatch.setattr(status, "status", lambda *_, **_options: report)
    words = ["--home", str(tmp_path)]
    assert run([*words, "status"]) == 0
    output = capsys.readouterr()
    assert output.err == warning + "\n"
    assert "Guardians" in output.out

    with terminal(monkeypatch, None, rows=40) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def visit() -> None:
            try:
                eventually(lambda: "❯ + New session" in screen.getvalue(), "start page", timeout=5)
                start = len(screen.getvalue())
                pipe.send_text("\x1b[B" * 3 + "\r")
                eventually(lambda: warning in screen.getvalue() and "No Guardians yet." in screen.getvalue(), "status page with its warning", timeout=5)
                shown = screen.getvalue()[start:]
                assert shown.index(warning) < shown.index("No Guardians yet.")
            finally:
                pipe.send_text("\r\x1b\r\x03")

        driving = driver.submit(visit)
        assert run(words) == 0
        driving.result()
