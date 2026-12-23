from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import cast

import pytest
from cli_runner import run, terminal
from legion.cli._start_page import start_page
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._guardian import Guardian
from legion.core._guardian_store import create_guardian
from legion.core._launch_record import launch_path, publish_launch
from legion.core._session_store import create_session, save_session, sessions_folder
from legion.core._settings_models import Agent
from legion.services.repository._repository import RepositoryError
from legion.services import limits, status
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


def test_start_page_keeps_sessions_visible_with_many_read_warnings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    for index in range(12):
        folder = sessions_folder(tmp_path) / f"{index:04x}"
        folder.mkdir(parents=True)
        (folder / "session.json").write_text("{", encoding="utf-8")
    session = create_session(tmp_path, "river", "fixture", "sample", tmp_path)

    assert run(["--home", str(tmp_path), "session", "list"]) == 0
    warnings = capsys.readouterr().err.splitlines()
    assert len(warnings) == 12

    with terminal(monkeypatch, "\x1b[A\r", columns=100, rows=24) as screen:
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=lambda _: 0) == 0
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
        entry = create_session(tmp_path, "river", "fixture", "sample", tmp_path / f"repo-{index}")
        save_session(tmp_path, replace(entry, title=f"Sample work {index}", pinned=index == 0))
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
        assert f"{ids[0]}  Sample work 0" in output
    assert "Sample work 0" in output

    with terminal(monkeypatch, "\x1b[B" * 6 + "\r\x1b[A\x1b[A\r\x1b" + "\x1b[B" * 4 + "\r", columns=width, rows=60) as full:
        assert run(argv) == 0
    assert "All sessions" in full.getvalue()
    assert ids[1] in full.getvalue()


def test_missing_folder_keeps_selection_and_explains_retry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = create_session(tmp_path, "river", "fixture", "sample", tmp_path / "missing")
    with terminal(monkeypatch, "\x1b[B\r\x1b\r", rows=24) as screen:
        assert run(["--home", str(tmp_path)]) == 0
    output = screen.getvalue()
    assert output.count(f"❯ {session.id}") >= 2
    assert f"The repository for session {session.id} is unavailable" in output
    assert "restore its original folder." in output


def test_enter_selects_a_session_and_shows_activity(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = create_session(tmp_path, "river", "fixture", "sample", tmp_path)
    launch_id = "1" * 32
    selected = []

    def launch(session_id: str | None) -> int:
        selected.append(session_id)
        return 0

    publish_launch(launch_path(tmp_path, launch_id), session.tool, session.account, guardian=session.guardian, repo=tmp_path, channel="", session_id=session.id)
    with terminal(monkeypatch, "\x1b[B\r", rows=24) as screen:
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=launch) == 0
    assert "active just now" in screen.getvalue()
    assert selected == [session.id]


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
    create_guardian(home, Guardian("river", "River", ["Review changes"]), "# River")
    report = status.status(tmp_path, home).model_copy(update={"problems": [{"problem": "Worker needs an update", "fix": "Deploy the worker"}]})
    started = Event()
    release = Event()
    reads = []

    def read(*_args: object, check_uv: bool = True) -> status.StatusReport:
        if not check_uv:
            reads.append(check_uv)
            started.set()
            release.wait()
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
                assert len(reads) == 1
            finally:
                release.set()
                pipe.send_text("\x1b[A\x1b[A\r\x03")

        checking = driver.submit(check)
        assert start_page(tmp_path, home, "legion", no_color=True, launch=lambda _: 0) == 0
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
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=lambda _: 0) == 0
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
        assert start_page(tmp_path, tmp_path, "legion", no_color=True, launch=lambda _: 0) == 0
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


@pytest.mark.parametrize(("keys", "visible"), [("\x1b[B" * 2, "Guardians yet. Run"), ("\x1b[B" * 4, "Next: add your first account")])
def test_start_page_opens_the_report(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, keys: str, visible: str) -> None:
    home = tmp_path / "home"
    create_session(home, "river", "fixture", "sample", tmp_path)
    before = {p.relative_to(home): p.read_bytes() if p.is_file() else None for p in home.rglob("*")}
    monkeypatch.chdir(tmp_path)
    with terminal(monkeypatch, None, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def visit() -> None:
            try:
                eventually(lambda: "❯ + New session" in screen.getvalue(), "start page", timeout=5)
                pipe.send_text(keys + "\r")
                eventually(lambda: visible in screen.getvalue(), "finished report", timeout=5)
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
    report = status.status(tmp_path, tmp_path).model_copy(update={"warnings": [warning]})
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
