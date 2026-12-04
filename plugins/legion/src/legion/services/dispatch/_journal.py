# The dispatch journal: one SQLite file of metadata (no brief text, environment, tokens or tool output).
import json
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import psutil

from legion.core import _home
from legion.core._process import SAME_START_TOLERANCE

FORMAT_VERSION = 1
BUSY_SECONDS = 5
TERMINAL = ("done", "failed", "stopped", "lost")
ACTIVE = ("starting", "running")

SCHEMA = """
CREATE TABLE dispatches (
  id TEXT PRIMARY KEY,
  request TEXT NOT NULL,
  launch TEXT NOT NULL,
  worktree_key TEXT NOT NULL, mode TEXT NOT NULL, caller TEXT NOT NULL,
  requested_at REAL NOT NULL, claim_by REAL NOT NULL, state TEXT NOT NULL,
  runner_pid INTEGER, runner_started REAL, child_pid INTEGER,
  started_at REAL, ended_at REAL, exit_code INTEGER, reason TEXT, session_id TEXT, checkout TEXT
);
CREATE INDEX dispatches_worktree ON dispatches (worktree_key, state);
CREATE TABLE calls (seq INTEGER PRIMARY KEY, at REAL NOT NULL, id TEXT, caller TEXT, outcome TEXT NOT NULL, reason TEXT);
"""


class DispatchError(Exception):
    pass


Row = dict[str, Any]


# One short immediate transaction. Without create, a missing journal reads as no rows (None).
@contextmanager
def _transaction(home: Path, *, create: bool = True) -> Iterator[sqlite3.Connection | None]:
    path = _home.dispatch_journal(home)
    if not path.exists():
        if not create:
            yield None
            return
        path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(path, timeout=BUSY_SECONDS, isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")
            try:
                _check_format(connection, path)
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
    except sqlite3.OperationalError as error:
        raise DispatchError("dispatch journal is busy; try again") from error


def _check_format(connection: sqlite3.Connection, path: Path) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version == FORMAT_VERSION:
        return
    has_tables = connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
    if version != 0 or has_tables:
        raise DispatchError(f"{path} has another format; move it aside")
    for statement in SCHEMA.split(";\n"):
        if statement.strip():
            connection.execute(statement)
    connection.execute(f"PRAGMA user_version = {FORMAT_VERSION}")
    if os.name == "posix":
        path.chmod(0o600)


def get(home: Path, id: str) -> Row | None:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return None
        row = connection.execute("SELECT * FROM dispatches WHERE id = ?", (id,)).fetchone()
    return dict(row) if row else None


# Insert the row `starting`. False when the ID already has a row (the caller then reads it).
def reserve(home: Path, id: str, *, request: dict[str, Any], launch: dict[str, Any], worktree_key: str, mode: str, caller: str, claim_seconds: float = 60, requested_at: float | None = None) -> bool:
    now = time.time() if requested_at is None else requested_at
    with _transaction(home) as connection:
        assert connection is not None
        created = connection.execute(
            "INSERT OR IGNORE INTO dispatches (id, request, launch, worktree_key, mode, caller, requested_at, claim_by, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'starting')",
            (id, json.dumps(request, sort_keys=True), json.dumps(launch, sort_keys=True), worktree_key, mode, caller, now, now + claim_seconds),
        )
        return created.rowcount == 1


# starting -> running for the one runner that arrives before claim_by. False: expired, claimed or unknown.
def claim(home: Path, id: str, runner_pid: int, runner_started: float | None) -> bool:
    now = time.time()
    with _transaction(home) as connection:
        assert connection is not None
        moved = connection.execute(
            "UPDATE dispatches SET state = 'running', runner_pid = ?, runner_started = ?, started_at = ? WHERE id = ? AND state = 'starting' AND claim_by >= ?",
            (runner_pid, runner_started, now, id, now),
        )
        return moved.rowcount == 1


def set_child(home: Path, id: str, runner_pid: int, child_pid: int) -> None:
    with _transaction(home) as connection:
        assert connection is not None
        connection.execute("UPDATE dispatches SET child_pid = ? WHERE id = ? AND state = 'running' AND runner_pid = ?", (child_pid, id, runner_pid))


# running -> a terminal state, only for the runner that holds the claim.
def finish(home: Path, id: str, runner_pid: int, state: str, *, exit_code: int | None, session_id: str | None = None, reason: str | None = None, checkout: str | None = None) -> bool:
    if state not in ("done", "failed", "stopped"):
        raise ValueError(f"a runner cannot finish as {state}")
    with _transaction(home) as connection:
        assert connection is not None
        moved = connection.execute(
            "UPDATE dispatches SET state = ?, ended_at = ?, exit_code = ?, session_id = ?, reason = ?, checkout = ? WHERE id = ? AND state = 'running' AND runner_pid = ?",
            (state, time.time(), exit_code, session_id, reason, checkout, id, runner_pid),
        )
        return moved.rowcount == 1


# Admission and wait both call this. Only a runner known to be gone becomes lost; any other error leaves the row.
def reconcile(home: Path) -> None:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return
        now = time.time()
        connection.execute(
            "UPDATE dispatches SET state = 'failed', ended_at = ?, reason = 'runner did not claim in time' WHERE state = 'starting' AND claim_by < ?",
            (now, now),
        )
        running = connection.execute("SELECT id, runner_pid, runner_started FROM dispatches WHERE state = 'running'").fetchall()
        for row in running:
            if _runner_gone(row["runner_pid"], row["runner_started"]):
                connection.execute("UPDATE dispatches SET state = 'lost', ended_at = ? WHERE id = ? AND state = 'running' AND runner_pid = ?", (now, row["id"], row["runner_pid"]))


def _runner_gone(pid: int | None, started: float | None) -> bool:
    if pid is None:
        return False
    try:
        process = psutil.Process(pid)
        if process.status() == psutil.STATUS_ZOMBIE:
            return True
        if started is None:
            return False
        return abs(process.create_time() - started) >= SAME_START_TOLERANCE.total_seconds()
    except psutil.NoSuchProcess:
        return True
    except psutil.Error:
        return False


# IDs of the active dispatches that a launch started.
def active_for_launch(home: Path, launch_id: str) -> list[str]:
    reconcile(home)
    with _transaction(home, create=False) as connection:
        if connection is None:
            return []
        rows = connection.execute("SELECT id, launch FROM dispatches WHERE state IN ('starting', 'running') ORDER BY requested_at, id").fetchall()
    return [row["id"] for row in rows if json.loads(row["launch"]).get("launch_id") == launch_id]
