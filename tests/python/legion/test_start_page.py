from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Event
from typing import cast

import pytest
from cli_runner import run, terminal
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from waiting import eventually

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
from legion.core._home import repo_key
from legion.core._launch_record import launch_path, publish_launch
from legion.core._session_store import create_session, save_session
from legion.core._settings_models import Agent
from legion.core._stop_event import registered
from legion.services import limits


def test_start_page_can_be_left_without_an_account_or_repository(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "home"
    monkeypatch.chdir(tmp_path)
    with terminal(monkeypatch, "\x1b\x1b\x1b[A\r", rows=24) as screen:
        assert run(["--home", str(home)]) == 0
    output = screen.getvalue()
    assert "❯ New session" in output
    assert "No sessions yet." in output
    for label in ("Guardians", "Limits", "Status", "Leave Legion?", "Exit"):
        assert label in output
    assert not home.exists()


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
        assert "Last used" in output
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


def test_enter_selects_a_running_session(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = create_session(tmp_path, "river", "fixture", "sample", tmp_path)
    launch_id = "1" * 32
    selected = []

    def launch(session_id: str | None) -> int:
        selected.append(session_id)
        return 0

    with registered(tmp_path, account=(session.tool, session.account), launch_id=launch_id, guardian=session.guardian, repo=repo_key(tmp_path), session_id=session.id):
        publish_launch(launch_path(tmp_path, launch_id), session.tool, session.account, guardian=session.guardian, repo=tmp_path, channel="", session_id=session.id)
        with terminal(monkeypatch, "\x1b[B\r", rows=24) as screen:
            assert start_page(tmp_path, no_color=True, launch=launch, views={}) == 0
    assert "just now · running" in screen.getvalue()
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
    finally:
        release.set()
    eventually(finished.is_set, "limits read finished")


def test_report_scrolls_on_the_first_down_press(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, None, rows=15) as screen, ThreadPoolExecutor(max_workers=1) as keys:
        pipe = cast(PipeInput, get_app_session().input)

        def move() -> None:
            try:
                eventually(lambda: "K" * 12 in screen.getvalue(), "first report screen", timeout=5)
                assert "L" * 12 not in screen.getvalue()
                pipe.send_text("\x1b[B")
                eventually(lambda: "L" * 12 in screen.getvalue(), "new line after one Down", timeout=5)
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
                eventually(lambda: "❯ New session" in screen.getvalue(), "start page", timeout=5)
                pipe.send_text(keys + "\r")
                eventually(lambda: visible in screen.getvalue(), "finished report", timeout=5)
            finally:
                pipe.send_text("\r\x1b\r\x03")

        driving = driver.submit(visit)
        assert run(["--home", str(home)]) == 0
        driving.result()
    assert {p.relative_to(home): p.read_bytes() if p.is_file() else None for p in home.rglob("*")} == before


def test_first_session_restores_the_headings_after_scrolling(monkeypatch: pytest.MonkeyPatch) -> None:
    actions = [Action(str(index), Cell(f"{index:04d}"), [Cell(chr(65 + index) * 12)]) for index in range(15)]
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
        assert page.choose(first=False) == "0"
        driving.result()


def test_launch_cancels_a_pending_limits_read(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    reading = Event()
    stopped = Event()

    def limits_view(stop_requested: Callable[[], bool]) -> View:
        reading.set()
        eventually(stop_requested, "launch to cancel the limits read", timeout=5)
        stopped.set()
        return View([])

    def launch(_selected: str | None) -> int:
        eventually(stopped.is_set, "limits reader to see cancellation", timeout=5)
        return 7

    with terminal(monkeypatch, None) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def open_limits_then_launch() -> None:
            try:
                eventually(lambda: "❯ New session" in screen.getvalue(), "start page", timeout=5)
                pipe.send_text("\x1b[B\r")
                eventually(reading.is_set, "limits read started", timeout=5)
                pipe.send_text("\r\x1b[A\r")
            except Exception:
                pipe.send_text("\x03")
                raise

        driving = driver.submit(open_limits_then_launch)
        assert start_page(tmp_path, no_color=True, launch=launch, views={"Limits": limits_view}) == 7
        driving.result()
