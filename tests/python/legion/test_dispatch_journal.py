# The dispatch journal and `legion wait`, with real SQLite files and real processes as runners.
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import psutil
import pytest

from cli_runner import run
from legion.services.dispatch import _journal, active_for_launch, wait

RUNNER = """
import sys, time
from pathlib import Path
from legion.services.dispatch import _journal
home, id, flag = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
import psutil
me = psutil.Process()
assert _journal.claim(home, id, me.pid, me.create_time())
Path(str(flag) + ".claimed").write_text(str(me.pid))
while not flag.exists():
    time.sleep(0.05)
_journal.finish(home, id, me.pid, "done", exit_code=0, session_id="s-1")
"""

RESERVER = """
import sys
from pathlib import Path
from legion.services.dispatch import _journal
home, id = Path(sys.argv[1]), sys.argv[2]
print(_journal.reserve(home, id, request=REQUEST, launch=LAUNCH, worktree_key="w", mode="build", caller=sys.argv[3]))
""".replace("REQUEST", "{'worktree': 'w', 'report': 'r'}").replace("LAUNCH", "{'fallback': 'f', 'log': 'l'}")


def reserve(home: Path, id: str = "task-1", *, report: Path | None = None, expected: int | None = None, launch_id: str = "", requested_at: float | None = None, claim_seconds: float = 60) -> bool:
    request: dict[str, object] = {"worktree": str(home / "wt"), "report": str(report or home / "report.md")}
    if expected:
        request["expected_minutes"] = expected
    return _journal.reserve(
        home,
        id,
        request=request,
        launch={"fallback": str(home / "fallback.md"), "log": str(home / "run.log"), "launch_id": launch_id},
        worktree_key="wt",
        mode="build",
        caller="test",
        requested_at=requested_at,
        claim_seconds=claim_seconds,
    )


def start_runner(home: Path, id: str, flag: Path) -> subprocess.Popen[bytes]:
    runner = subprocess.Popen([sys.executable, "-c", RUNNER, str(home), id, str(flag)])
    deadline = time.monotonic() + 30
    while not Path(str(flag) + ".claimed").exists():
        assert time.monotonic() < deadline, "runner did not claim"
        assert runner.poll() is None
        time.sleep(0.05)
    return runner


def collect(home: Path, id: str, capsys: pytest.CaptureFixture[str], *extra: str) -> tuple[int, list[str]]:
    capsys.readouterr()
    code = run(["--home", str(home), "wait", id, *extra])
    captured = capsys.readouterr()
    return code, (captured.out + captured.err).splitlines()


def test_wait_for_an_unknown_id_exits_2_and_creates_no_journal(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, lines = collect(tmp_path, "missing-id", capsys, "--timeout", "0")
    assert (code, lines) == (2, ["unknown dispatch missing-id"])
    assert not (tmp_path / ".legion" / "dispatch.sqlite3").exists()


def test_concurrent_reservations_of_one_id_make_one_row(tmp_path: Path) -> None:
    runners = [subprocess.Popen([sys.executable, "-c", RESERVER, str(tmp_path), "same-id", f"caller-{n}"], stdout=subprocess.PIPE, text=True) for n in range(4)]
    answers = [process.communicate(timeout=60)[0].strip() for process in runners]
    assert sorted(answers) == ["False", "False", "False", "True"]
    with sqlite3.connect(tmp_path / ".legion" / "dispatch.sqlite3") as connection:
        assert connection.execute("SELECT count(*) FROM dispatches").fetchone() == (1,)


def test_a_reserved_dispatch_waits_as_pending_with_exit_5(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path, expected=30)
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert code == 5
    assert lines[0] == "pending: task-1 starting (expected 30)"
    assert lines[1] == f"report: {tmp_path / 'report.md'} (missing)"
    assert lines[2] == f"fallback: {tmp_path / 'fallback.md'} (missing)"
    assert lines[3] == f"log: {tmp_path / 'run.log'}"


def test_an_unclaimed_row_past_its_deadline_fails_and_a_late_claim_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path, claim_seconds=-1)
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert code == 1
    assert lines[0] == "failed: task-1: runner did not claim in time"
    assert not _journal.claim(tmp_path, "task-1", os.getpid(), None)
    assert _journal.get(tmp_path, "task-1")["state"] == "failed"  # type: ignore[index]


def test_a_claim_before_the_deadline_runs_and_the_runner_finish_reads_done(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path, launch_id="launch-a")
    flag = tmp_path / "release"
    runner = start_runner(tmp_path, "task-1", flag)
    try:
        code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
        assert (code, lines[0]) == (5, "pending: task-1 running 0 min")
        assert active_for_launch(tmp_path, "launch-a") == ["task-1"]
        assert active_for_launch(tmp_path, "launch-b") == []
        flag.touch()
        runner.wait(timeout=30)
    finally:
        runner.kill()
    (tmp_path / "report.md").write_text("done", encoding="utf-8")
    code, lines = collect(tmp_path, "task-1", capsys)
    assert code == 0
    assert lines[0] == "done: task-1 exit 0 after 0 min"
    assert lines[1] == f"report: {tmp_path / 'report.md'} (present)"
    assert "session: s-1" in lines
    assert active_for_launch(tmp_path, "launch-a") == []


def test_a_killed_claimed_runner_makes_the_dispatch_lost(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path)
    runner = start_runner(tmp_path, "task-1", tmp_path / "never")
    runner.kill()
    runner.wait(timeout=30)
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert code == 4
    assert lines[0] == f"lost: task-1: runner ended without a finish; {tmp_path / 'wt'} is retired"
    assert not _journal.finish(tmp_path, "task-1", runner.pid, "done", exit_code=0)


def test_a_live_process_with_another_start_time_reads_as_a_gone_runner(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path)
    me = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", me.pid, me.create_time() - 3600)
    assert collect(tmp_path, "task-1", capsys, "--timeout", "0")[0] == 4


def test_a_live_runner_with_the_recorded_start_time_stays_running(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path)
    me = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", me.pid, me.create_time())
    assert collect(tmp_path, "task-1", capsys, "--timeout", "0")[0] == 5


@pytest.mark.parametrize(
    ("state", "reason", "code", "first"),
    [
        ("failed", "tool exited", 1, "failed: task-1 exit 3 after 0 min: tool exited"),
        ("stopped", "stopped by an update", 3, "stopped: task-1: stopped by an update"),
    ],
)
def test_failed_and_stopped_runs_read_with_their_reason_and_exit_code(tmp_path: Path, capsys: pytest.CaptureFixture[str], state: str, reason: str, code: int, first: str) -> None:
    reserve(tmp_path)
    me = psutil.Process()
    assert _journal.claim(tmp_path, "task-1", me.pid, me.create_time())
    assert _journal.finish(tmp_path, "task-1", me.pid, state, exit_code=3 if state == "failed" else None, reason=reason, checkout="changed")
    result_code, lines = collect(tmp_path, "task-1", capsys)
    assert (result_code, lines[0]) == (code, first)
    assert lines[-1] == "checkout: changed"


def test_a_first_wait_returns_overdue_at_the_expected_end_then_a_fresh_wait_blocks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    reserve(tmp_path, expected=1, requested_at=time.time() - 59, claim_seconds=3600)
    began = time.monotonic()
    code, lines = collect(tmp_path, "task-1", capsys)
    assert (code, lines[0]) == (5, "overdue: task-1 starting (expected 1)")
    assert time.monotonic() - began < 30
    began = time.monotonic()
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "2")
    assert (code, lines[0]) == (5, "overdue: task-1 starting (expected 1)")
    assert time.monotonic() - began >= 1.5


def test_a_journal_with_another_format_is_refused_untouched(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / ".legion" / "dispatch.sqlite3"
    path.parent.mkdir()
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 7")
    connection.close()
    before = path.read_bytes()
    code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    assert (code, lines) == (2, [f"{path} has another format; move it aside"])
    assert path.read_bytes() == before


def test_a_journal_locked_by_another_connection_reads_busy(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    reserve(tmp_path)
    monkeypatch.setattr(_journal, "BUSY_SECONDS", 0.2)
    holder = sqlite3.connect(tmp_path / ".legion" / "dispatch.sqlite3", isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        code, lines = collect(tmp_path, "task-1", capsys, "--timeout", "0")
    finally:
        holder.close()
    assert (code, lines) == (2, ["dispatch journal is busy; try again"])


def test_the_journal_stores_no_brief_text_and_is_a_real_file_under_the_home(tmp_path: Path) -> None:
    reserve(tmp_path)
    with sqlite3.connect(tmp_path / ".legion" / "dispatch.sqlite3") as connection:
        columns = [row[1] for row in connection.execute("PRAGMA table_info(dispatches)")]
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)
    assert "brief" not in columns
    assert wait(tmp_path, "task-1", 0).code == 5
