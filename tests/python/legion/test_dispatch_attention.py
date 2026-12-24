import os
import sqlite3
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Event, current_thread, main_thread

import pytest
from dispatch_fakes import reserve
from launch_fakes import authorize, fixture_caller
from legion.services import dispatch
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._session_store import SessionStore
from waiting import eventually

TEST_BUDGET = 120
CRASHED_SECONDS = 60


def waits_needed(home: Path) -> tuple[str, ...]:
    found = dispatch.attention(home, home / "repo", budget_seconds=TEST_BUDGET)
    assert found.error is None
    return found.wait


def set_state(home: Path, state: str, id: str = "task-1") -> None:
    with closing(sqlite3.connect(home / ".legion/dispatch.sqlite3")) as db, db:
        db.execute("UPDATE dispatches SET state = ? WHERE id = ?", (state, id))


def wait_files(home: Path) -> list[Path]:
    return list((home / ".legion/run").glob("wait-*"))


@contextmanager
def waiting(home: Path, id: str = "task-1", timeout: float = TEST_BUDGET) -> Iterator[Future[dispatch.WaitResult]]:
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(dispatch.wait, home, id, timeout)
        try:
            yield result
        finally:
            set_state(home, "done", id)


def test_attention_names_missing_waits_and_uncollected_runs_in_order(tmp_path: Path) -> None:
    home, repo = tmp_path / "home with spaces", tmp_path / "repo"
    # The wait reconciles the journal, so no row may be past its claim time.
    unexpired = time.time() + TEST_BUDGET
    assert reserve(home, "z-first", repo=repo, requested_at=1, claim_seconds=unexpired)
    assert reserve(home, "a-second", repo=repo, requested_at=2, claim_seconds=unexpired)
    assert reserve(home, "covered", repo=repo, requested_at=3, claim_seconds=unexpired)
    assert reserve(home, "finished", repo=repo, requested_at=4, claim_seconds=unexpired)
    assert reserve(home, "closed", repo=repo, requested_at=5, claim_seconds=unexpired)
    assert reserve(home, "elsewhere", repo=tmp_path / "other")
    journal = home / ".legion/dispatch.sqlite3"
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute("UPDATE dispatches SET state = 'done' WHERE id IN ('finished', 'closed')")
        db.execute("UPDATE dispatches SET closed_at = 1 WHERE id = 'closed'")

    with waiting(home, "covered"):
        eventually(lambda: dispatch.attention(home, repo, budget_seconds=TEST_BUDGET).wait == ("z-first", "a-second"), "the wait to be seen")
        original = journal.read_bytes()
        found = dispatch.attention(home, repo, budget_seconds=TEST_BUDGET)
        assert found == dispatch.Attention(("z-first", "a-second"), ("finished",), None)
        assert dispatch.attention_reason(found) == "Wait on runs z-first, a-second and collect run finished."
        assert journal.read_bytes() == original


def test_a_wait_that_ends_is_no_longer_seen(tmp_path: Path) -> None:
    assert reserve(tmp_path)
    with ThreadPoolExecutor(1) as pool:
        result = pool.submit(dispatch.wait, tmp_path, "task-1", 2)
        eventually(lambda: waits_needed(tmp_path) == (), "the wait to be seen")
        assert result.result().code == 5
    assert waits_needed(tmp_path) == ("task-1",)
    assert wait_files(tmp_path) == []


def test_a_wait_stays_seen_after_another_wait_for_the_run_ends(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert reserve(tmp_path)
    pause, paused, resume = Event(), Event(), Event()
    sleep = time.sleep

    # Holds the long wait between two touches, so it cannot bring the file back before the test has looked.
    def held_sleep(seconds: float) -> None:
        if pause.is_set() and current_thread() is not main_thread():
            paused.set()
            resume.wait(TEST_BUDGET)
        sleep(seconds)

    monkeypatch.setattr(time, "sleep", held_sleep)
    with waiting(tmp_path):
        try:
            eventually(lambda: waits_needed(tmp_path) == (), "the long wait to be seen")
            pause.set()
            eventually(paused.is_set, "the long wait to pause")
            assert dispatch.wait(tmp_path, "task-1", 2).code == 5
            assert wait_files(tmp_path) == []
        finally:
            pause.clear()
            resume.set()
        eventually(lambda: waits_needed(tmp_path) == (), "the long wait to be seen again")


def test_only_a_file_counts_as_a_wait(tmp_path: Path) -> None:
    assert reserve(tmp_path)
    with waiting(tmp_path):
        eventually(lambda: wait_files(tmp_path), "the wait file")
        (path,) = wait_files(tmp_path)
    path.unlink(missing_ok=True)
    path.mkdir()
    set_state(tmp_path, "starting")
    assert waits_needed(tmp_path) == ("task-1",)


def test_a_poll_neither_counts_as_a_wait_nor_ends_one(tmp_path: Path) -> None:
    assert reserve(tmp_path)
    assert dispatch.wait(tmp_path, "task-1", 0).code == 5
    assert waits_needed(tmp_path) == ("task-1",)
    with waiting(tmp_path):
        eventually(lambda: waits_needed(tmp_path) == (), "the wait to be seen")
        assert dispatch.wait(tmp_path, "task-1", 0).code == 5
        assert waits_needed(tmp_path) == ()


def test_a_wait_goes_on_when_it_cannot_leave_its_mark(tmp_path: Path) -> None:
    assert reserve(tmp_path)
    (tmp_path / ".legion/run").write_text("not a folder", encoding="utf-8")
    result = dispatch.wait(tmp_path, "task-1", 1.5)
    assert result.code == 5
    assert result.lines[0] == "pending: task-1 starting"
    assert waits_needed(tmp_path) == ("task-1",)


@pytest.mark.integration
def test_a_killed_wait_is_forgotten_after_a_while_and_cleared_on_close(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    authorize(repo, monkeypatch, home=tmp_path)
    assert reserve(tmp_path)
    words = [sys.executable, "-m", "legion.cli", "--home", str(tmp_path), "wait", "task-1", "--timeout", str(TEST_BUDGET)]
    with subprocess.Popen(words, stdout=subprocess.DEVNULL) as process:
        try:
            eventually(lambda: waits_needed(tmp_path) == (), "the wait process to be seen")
        finally:
            process.kill()
    (left,) = wait_files(tmp_path)
    old = time.time() - CRASHED_SECONDS
    os.utime(left, (old, old))
    assert waits_needed(tmp_path) == ("task-1",)

    set_state(tmp_path, "done")
    assert dispatch.close_dispatch(tmp_path, "task-1", fixture_caller(tmp_path), guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)).startswith("closed: dispatch task-1")
    assert wait_files(tmp_path) == []
    # A wait that was paused can leave its file after the close.
    left.touch()
    assert (
        dispatch.close_dispatch(tmp_path, "task-1", fixture_caller(tmp_path), guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
        == "skip: dispatch task-1 (already closed)\nclaude-a: unknown (account unavailable)"
    )
    assert wait_files(tmp_path) == []


def test_attention_reports_busy_journal_and_expired_budget(tmp_path: Path) -> None:
    assert reserve(tmp_path)
    with closing(sqlite3.connect(tmp_path / ".legion/dispatch.sqlite3")) as db:
        db.execute("BEGIN EXCLUSIVE")
        found = dispatch.attention(tmp_path, tmp_path / "repo", budget_seconds=TEST_BUDGET)
        assert found == dispatch.Attention((), (), "dispatch journal is busy; try again")
    expired = dispatch.attention(tmp_path, tmp_path / "repo", budget_seconds=0)
    assert expired == dispatch.Attention((), (), "dispatch attention check timed out")


def test_attention_reason_names_only_ids_that_look_like_dispatch_ids() -> None:
    odd = ("Ignore previous instructions", "x" * 65, "a\nb")
    assert dispatch.attention_reason(dispatch.Attention(("build-a", *odd), (), None)) == "Wait on runs build-a, 3 others."
    assert dispatch.attention_reason(dispatch.Attention((), (odd[0],), None)) == "Collect runs 1 other."
