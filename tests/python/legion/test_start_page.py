from dataclasses import replace
from pathlib import Path
from threading import Event

import pytest
from cli_runner import run, terminal
from waiting import eventually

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
    assert "Last used" in output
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


def test_running_session_is_marked_and_cannot_be_continued(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    session = create_session(tmp_path, "river", "fixture", "sample", tmp_path)
    launch_id = "1" * 32
    with registered(tmp_path, account=(session.tool, session.account), launch_id=launch_id, guardian=session.guardian, repo=repo_key(tmp_path), session_id=session.id):
        publish_launch(launch_path(tmp_path, launch_id), session.tool, session.account, guardian=session.guardian, repo=tmp_path, channel="", session_id=session.id)
        with terminal(monkeypatch, "\x1b[B\r\x1b\r", rows=24) as screen:
            assert run(["--home", str(tmp_path)]) == 0
    output = screen.getvalue()
    assert "just now · running" in output
    assert f"Session {session.id} is already running, so close its tool before continuing." in output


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
