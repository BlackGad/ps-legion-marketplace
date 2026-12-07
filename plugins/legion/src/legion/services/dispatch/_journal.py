# The dispatch journal: one SQLite file of metadata (no brief text, environment, tokens or tool output).
import json
import math
import os
import sqlite3
import time
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psutil
from filelock import Timeout

from legion.core import _home, _stop_event
from legion.services.dispatch import _attachments
from legion.services.dispatch._contained_engine import Owner
from legion.services.dispatch._security import SecurityError

FORMAT_VERSION = 1
BUSY_SECONDS = 5
TERMINAL = ("done", "failed", "stopped", "lost")
ACTIVE = ("starting", "running")
UPDATE_FORCE_STOP = "force-stopped by legion update"
FORGET_CONTAINER_HINT = "if the recorded engine and its containers are permanently gone, run legion forget-container {id} --engine-gone"

SCHEMA = """
CREATE TABLE dispatches (
  id TEXT PRIMARY KEY,
  request TEXT NOT NULL,
  launch TEXT NOT NULL,
  worktree_key TEXT NOT NULL, mode TEXT NOT NULL, caller TEXT NOT NULL,
  requested_at REAL NOT NULL, claim_by REAL NOT NULL, state TEXT NOT NULL,
  runner_pid INTEGER, runner_started REAL,
  started_at REAL, ended_at REAL, exit_code INTEGER, reason TEXT, session_id TEXT, checkout TEXT, closed_at REAL
);
CREATE INDEX dispatches_worktree ON dispatches (worktree_key, state);
"""

# The format-1 launch keys "remote" and "remote_outcome" record exchange settlement.
# The worker alias and identity are separate from that obligation.


class DispatchError(Exception):
    pass


Row = sqlite3.Row


UNREADABLE = "{} is not a readable journal; move it aside"
BUSY = "dispatch journal is busy; try again"


@dataclass(frozen=True)
class Dispatch:
    id: str
    task: str | None
    account: str
    mode: str
    state: str
    started: str | None
    report: str
    runner_pid: int | None
    runner_started: float | None


# A regular file where the journal folder should be is unreadable, not a link; real links keep their refusal.
def _journal_path(home: Path) -> Path:
    try:
        return _home.dispatch_journal(home)
    except ValueError:
        folder = home / ".legion"
        if folder.is_file() and not _home.is_reparse(folder):
            raise DispatchError(UNREADABLE.format(folder / "dispatch.sqlite3")) from None
        raise


def read_dispatches(home: Path, *, repo: Path | None = None, include_finished: bool = False, include_update_stopped: bool = False, busy_seconds: float = BUSY_SECONDS) -> list[Dispatch]:
    path = _journal_path(home)
    if not path.exists():
        return []
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=busy_seconds)) as connection:
            connection.row_factory = sqlite3.Row
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == 0 and not connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                return []
            if not _current_format(connection, version):
                raise DispatchError(f"{path} has another format; move it aside")
            query = "SELECT * FROM dispatches WHERE state IN ('starting', 'running')"
            if include_finished:
                query += " OR closed_at IS NULL"
            parameters = ()
            if include_update_stopped:
                query += " OR (state = 'stopped' AND reason LIKE ? || '%')"
                parameters = (UPDATE_FORCE_STOP,)
            rows = connection.execute(query + " ORDER BY requested_at, id", parameters).fetchall()
    except sqlite3.DatabaseError as error:
        # A read-only reader cannot recover a rollback journal left by a crashed writer.
        if getattr(error, "sqlite_errorcode", 0) & 0xFF == sqlite3.SQLITE_READONLY:
            raise DispatchError(BUSY) from error
        if isinstance(error, sqlite3.OperationalError) and ("locked" in str(error) or "busy" in str(error)):
            raise DispatchError(BUSY) from error
        raise DispatchError(UNREADABLE.format(path)) from error
    except OSError as error:
        raise DispatchError(UNREADABLE.format(path)) from error
    repository = _home.resolve_directory(repo) if repo is not None else None
    dispatches = []
    try:
        for row in rows:
            request = json.loads(row["request"])
            row_repo = Path(request["repo"])
            if repository is not None and not _home.same_path(repository, _home.resolve_directory(row_repo)):
                continue
            task, account, report = request.get("task"), request["account"], request["report"]
            if not isinstance(account, str) or not isinstance(report, str) or not (task is None or isinstance(task, str)):
                raise DispatchError(UNREADABLE.format(path))
            started = row["started_at"]
            dispatches.append(
                Dispatch(
                    id=row["id"],
                    task=task,
                    account=account,
                    mode=row["mode"],
                    state=row["state"],
                    started=datetime.fromtimestamp(started, UTC).isoformat().replace("+00:00", "Z") if started is not None else None,
                    report=report,
                    runner_pid=row["runner_pid"],
                    runner_started=row["runner_started"],
                )
            )
    except (KeyError, TypeError, ValueError, OverflowError) as error:
        raise DispatchError(UNREADABLE.format(path)) from error
    return dispatches


# One short immediate transaction. Without create, a missing journal reads as no rows (None).
@contextmanager
def _transaction(home: Path, *, create: bool = True) -> Iterator[sqlite3.Connection | None]:
    path = _journal_path(home)
    try:
        if not _prepare(home, path, create=create):
            yield None
            return
    except OSError:
        raise DispatchError(UNREADABLE.format(path)) from None
    try:
        with closing(sqlite3.connect(path, timeout=BUSY_SECONDS, isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            # TRUNCATE keeps the rollback file in place instead of deleting and recreating it.
            connection.execute("PRAGMA journal_mode = TRUNCATE")
            connection.execute("BEGIN IMMEDIATE")
            try:
                _check_format(connection, path)
                yield connection
                connection.execute("COMMIT")
            except BaseException:
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
                raise
    except sqlite3.DatabaseError as error:
        if isinstance(error, sqlite3.OperationalError) and ("locked" in str(error) or "busy" in str(error)):
            raise DispatchError(BUSY) from error
        raise DispatchError(UNREADABLE.format(path)) from error
    except OSError:
        raise DispatchError(UNREADABLE.format(path)) from None


# False when there is no journal and none should be made. Links are refused lexically before any file is touched.
def _prepare(home: Path, path: Path, *, create: bool) -> bool:
    rollback = path.with_name(path.name + "-journal")
    if not _home.owner_path_safe(rollback, home):
        raise DispatchError(_home.link_refusal(rollback))
    if not path.exists():
        if not create:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
    elif not path.is_file():
        raise DispatchError(UNREADABLE.format(path))
    # Like the other files in the home, the journal is protected by the home's own permissions; POSIX also keeps both files owner-only.
    if os.name == "posix":
        for file in (path, rollback):
            if not file.exists():
                os.close(os.open(file, os.O_CREAT | os.O_RDWR, 0o600))
            file.chmod(0o600)
    return True


def _current_format(connection: sqlite3.Connection, version: int) -> bool:
    return version == FORMAT_VERSION and connection.execute("SELECT 1 FROM pragma_table_info('dispatches') WHERE name = 'closed_at'").fetchone() is not None


def _check_format(connection: sqlite3.Connection, path: Path) -> None:
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if _current_format(connection, version):
        return
    has_tables = connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
    if version != 0 or has_tables:
        raise DispatchError(f"{path} has another format; move it aside")
    for statement in SCHEMA.split(";\n"):
        if statement.strip():
            connection.execute(statement)
    connection.execute(f"PRAGMA user_version = {FORMAT_VERSION}")


def get(home: Path, id: str) -> Row | None:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return None
        row = connection.execute("SELECT * FROM dispatches WHERE id = ?", (id,)).fetchone()
    return row


def worktree_conflict(home: Path, key: str, mode: str) -> tuple[str, str] | None:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return None
        row = connection.execute(
            """SELECT id, COALESCE(json_extract(launch, '$.remote'), state) AS conflict FROM dispatches WHERE worktree_key = ?
               AND (json_extract(launch, '$.remote') IS NOT NULL
                    OR (json_extract(launch, '$.worker') IS NULL AND json_extract(launch, '$.remote_outcome') IS NULL
                        AND (state = 'lost' OR (state = 'stopped' AND reason LIKE ? || '%')
                             OR (state IN ('starting', 'running') AND (? = 'build' OR mode = 'build')))))
               ORDER BY state IN ('starting', 'running'), requested_at, id LIMIT 1""",
            (key, UPDATE_FORCE_STOP, mode),
        ).fetchone()
    return (row["id"], row["conflict"]) if row else None


# The active dispatch that holds an account's folder, if any.
def account_dispatch(home: Path, account: str, folder: Path, *, contained_only: bool = False) -> str | None:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return None
        rows = connection.execute(
            "SELECT id, request, launch FROM dispatches WHERE json_extract(launch, '$.worker') IS NULL "
            "AND (state IN ('starting', 'running') OR json_extract(launch, '$.container_pending') = 1) ORDER BY requested_at, id"
        ).fetchall()
    for row in rows:
        launch = json.loads(row["launch"])
        contained = launch.get("security") == "contained"
        if contained_only and not contained:
            continue
        if json.loads(row["request"])["account"] == account:
            return row["id"]
        if held_folder := launch.get("fingerprint", [None, None, None])[2]:
            held = Path(held_folder)
            if _home.is_under(folder, held, allow_equal=True) or _home.is_under(held, folder):
                return row["id"]
    return None


def reserved_outputs(home: Path) -> set[Path]:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return set()
        rows = connection.execute("SELECT request FROM dispatches WHERE state IN ('starting', 'running') OR json_extract(launch, '$.remote') IS NOT NULL").fetchall()
    outputs = set()
    for row in rows:
        request = json.loads(row["request"])
        outputs.update(Path(request[key]) for key in ("report", "stdout", "log", "fallback"))
        outputs.update(Path(path) for path in request.get("streams", {}))
    return outputs


def fail_unclaimed(home: Path, id: str, reason: str) -> None:
    with _transaction(home) as connection:
        assert connection is not None
        connection.execute(
            "UPDATE dispatches SET state = 'failed', ended_at = ?, reason = ?, launch = json_remove(launch, '$.remote') WHERE id = ? AND state = 'starting'",
            (time.time(), reason, id),
        )


def record_spawn_identity(home: Path, id: str, pid: int, started: float) -> None:
    with _transaction(home) as connection:
        assert connection is not None
        connection.execute("UPDATE dispatches SET runner_pid = ?, runner_started = ? WHERE id = ? AND state = 'starting'", (pid, started, id))


# Insert the row `starting`. False when the ID already has a row (the caller then reads it).
# The request record carries what a dashboard shows: where the work is, its paths, who runs it and who asked. `launch` adds what the runner needs.
def reserve(
    home: Path,
    id: str,
    *,
    repo: str,
    worktree: str,
    worktree_key: str,
    brief: str,
    task: str | None,
    report: str,
    stdout: str,
    log: str,
    fallback: str,
    temp: str,
    account: str,
    tool: str,
    model: str | None,
    mode: str,
    caller: str,
    launch_id: str,
    expected_minutes: int | None,
    streams: Mapping[str, str] | None = None,
    launch: Mapping[str, object] | None = None,
    claim_seconds: float = 60,
    requested_at: float | None = None,
) -> bool:
    request = {
        "repo": repo,
        "worktree": worktree,
        "brief": brief,
        "task": task,
        "report": report,
        "stdout": stdout,
        "log": log,
        "fallback": fallback,
        **({"streams": dict(streams)} if streams else {}),
        "temp": temp,
        "account": account,
        "tool": tool,
        "model": model,
        "mode": mode,
        "caller": caller,
        "expected_minutes": expected_minutes,
    }
    frozen = {**(launch or {}), "launch_id": launch_id}
    with _transaction(home) as connection:
        assert connection is not None
        now = time.time() if requested_at is None else requested_at
        created = connection.execute(
            "INSERT OR IGNORE INTO dispatches (id, request, launch, worktree_key, mode, caller, requested_at, claim_by, state) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'starting')",
            (id, json.dumps(request, sort_keys=True), json.dumps(frozen, sort_keys=True), worktree_key, mode, caller, now, now + claim_seconds),
        )
        return created.rowcount == 1


# starting -> running for the one runner that arrives before claim_by. The clock is read inside the transaction, after any lock wait.
# False: expired, claimed or unknown.
def claim(home: Path, id: str, runner_pid: int, runner_started: float | None) -> bool:
    if runner_started is None or not math.isfinite(runner_started) or runner_started <= 0:
        raise DispatchError("the runner's start time is unreadable; cannot claim")
    with _transaction(home) as connection:
        assert connection is not None
        now = time.time()
        moved = connection.execute(
            "UPDATE dispatches SET state = 'running', runner_pid = ?, runner_started = ?, started_at = ? WHERE id = ? AND state = 'starting' AND claim_by >= ?",
            (runner_pid, runner_started, now, id, now),
        )
        return moved.rowcount == 1


# The recorded line of a limit hit while the run is still working; a finish, an update stop or a lost runner keeps it.
def record_quota(home: Path, id: str, runner_pid: int, line: str) -> bool:
    with _transaction(home) as connection:
        assert connection is not None
        moved = connection.execute("UPDATE dispatches SET reason = ? WHERE id = ? AND state = 'running' AND runner_pid = ?", (line, id, runner_pid))
        return moved.rowcount == 1


# running -> a terminal state, only for the runner that holds the claim.
def finish(
    home: Path,
    id: str,
    runner_pid: int,
    state: str,
    *,
    exit_code: int | None,
    session_id: str | None = None,
    reason: str | None = None,
    checkout: str | None = None,
    settlement_cleanup: bool = False,
    clear_pending: bool = False,
    result_collected: bool = False,
    quota_reset: datetime | None = None,
) -> bool:
    if state not in TERMINAL or (state == "lost" and (settlement_cleanup or clear_pending)):
        raise ValueError(f"a runner cannot finish as {state}")
    if settlement_cleanup and clear_pending:
        raise ValueError("cannot both keep and clear settlement cleanup")
    with _transaction(home) as connection:
        assert connection is not None
        moved = connection.execute(
            "UPDATE dispatches SET state = ?, ended_at = ?, exit_code = ?, session_id = ?, reason = ?, checkout = ?, "
            "launch = CASE WHEN ? THEN json_set(launch, '$.remote', 'cleanup', '$.remote_outcome', ?) "
            "WHEN ? THEN json_remove(launch, '$.remote') ELSE launch END "
            "WHERE id = ? AND state = 'running' AND runner_pid = ? AND (NOT ? OR json_extract(launch, '$.remote') = 'pending')",
            (
                state,
                time.time(),
                exit_code,
                session_id,
                reason,
                checkout,
                settlement_cleanup,
                "collected" if result_collected or state == "done" else state,
                clear_pending,
                id,
                runner_pid,
                settlement_cleanup or clear_pending or state == "lost",
            ),
        )
        if moved.rowcount and quota_reset is not None:
            _save_block(connection, id, quota_reset)
    return moved.rowcount == 1


def clear_cleanup(home: Path, id: str) -> bool:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return False
        cleared = connection.execute(
            "UPDATE dispatches SET launch = json_remove(launch, '$.remote') WHERE id = ? AND json_extract(launch, '$.remote') = 'cleanup'",
            (id,),
        )
    return cleared.rowcount == 1


def finish_late(
    home: Path,
    id: str,
    previous: str,
    *,
    succeeded: bool,
    exit_code: int | None,
    session_id: str | None = None,
    quota: str | None = None,
    checkout: str | None = None,
    quota_reset: datetime | None = None,
) -> bool:
    if previous not in ("lost", "stopped"):
        raise ValueError(f"cannot collect a dispatch in state {previous}")
    state = "stopped" if previous == "stopped" else ("done" if succeeded else "failed")
    note = ". ".join(part for part in ("collected later" if previous == "lost" else None, quota) if part)
    with _transaction(home, create=False) as connection:
        if connection is None:
            return False
        recorded = connection.execute(
            "UPDATE dispatches SET state = ?, exit_code = ?, session_id = ?, checkout = ?, "
            "reason = CASE WHEN ? = '' THEN reason ELSE COALESCE(reason || '. ', '') || ? END, "
            "launch = json_set(launch, '$.remote', 'cleanup', '$.remote_outcome', 'collected') "
            "WHERE id = ? AND state = ? AND json_extract(launch, '$.remote') = 'pending'",
            (state, exit_code, None if previous == "lost" else session_id, checkout, note, note, id, previous),
        )
        if recorded.rowcount and quota_reset is not None:
            _save_block(connection, id, quota_reset)
    return recorded.rowcount == 1


def _save_block(connection: sqlite3.Connection, id: str, reset: datetime) -> None:
    connection.execute("UPDATE dispatches SET launch = json_set(launch, '$.quota_reset', ?) WHERE id = ?", (reset.astimezone(UTC).isoformat(timespec="microseconds"), id))


def saved_block(home: Path, fingerprint: list[str | None], model: str | None) -> datetime | None:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return None
        (reset,) = connection.execute(
            "SELECT max(json_extract(launch, '$.quota_reset')) FROM dispatches WHERE json_extract(launch, '$.fingerprint') = ? "
            "AND json_extract(request, '$.model') IS ? AND json_extract(launch, '$.quota_reset') > ?",
            (json.dumps(fingerprint, separators=(",", ":")), model, datetime.now(UTC).isoformat(timespec="microseconds")),
        ).fetchone()
    return datetime.fromisoformat(reset) if reset is not None else None


def abandon_result(home: Path, id: str, reason: str) -> bool:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return False
        abandoned = connection.execute(
            "UPDATE dispatches SET launch = json_set(json_remove(launch, '$.remote'), '$.remote_outcome', 'abandoned'), reason = ? "
            "WHERE id = ? AND state IN ('lost', 'stopped') AND json_extract(launch, '$.remote') = 'pending'",
            (reason, id),
        )
    return abandoned.rowcount == 1


def confirm_abandon_cleanup(home: Path, id: str, reason: str) -> bool:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return False
        confirmed = connection.execute("UPDATE dispatches SET reason = ? WHERE id = ? AND json_extract(launch, '$.remote_outcome') = 'abandoned'", (reason, id))
    return confirmed.rowcount == 1


def unsettled(home: Path, *, account: str | None = None, worker: str | None = None) -> list[str]:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return []
        rows = connection.execute(
            "SELECT id FROM dispatches WHERE json_extract(launch, '$.remote') IS NOT NULL "
            "AND (? IS NULL OR json_extract(request, '$.account') = ?) AND (? IS NULL OR json_extract(launch, '$.worker') = ?) ORDER BY requested_at, id",
            (account, account, worker, worker),
        ).fetchall()
    return [row["id"] for row in rows]


def record_update_stop(home: Path, dispatch: Dispatch) -> None:
    with _transaction(home, create=False) as connection:
        if connection is not None:
            # A limit hit line recorded while running stays after the stop marker.
            connection.execute(
                "UPDATE dispatches SET state = 'stopped', ended_at = ?, reason = ? || COALESCE('. ' || reason, '')"
                " WHERE id = ? AND state IN ('starting', 'running') AND runner_pid = ? AND runner_started = ?",
                (time.time(), UPDATE_FORCE_STOP, dispatch.id, dispatch.runner_pid, dispatch.runner_started),
            )


def record_container(home: Path, id: str, container_id: str | None = None) -> bool:
    # Set the cleanup obligation before up. Keep the exact ID once the runner receives it.
    with _transaction(home) as connection:
        assert connection is not None
        moved = connection.execute(
            "UPDATE dispatches SET launch = json_set(launch, '$.container_pending', 1, '$.container_id', ?) WHERE id = ? AND state = 'running' AND json_extract(launch, '$.container_abort') IS NULL",
            (container_id, id),
        )
    return moved.rowcount == 1


def cancel_container_start(home: Path, id: str) -> None:
    with _transaction(home) as connection:
        assert connection is not None
        connection.execute("UPDATE dispatches SET launch = json_set(launch, '$.container_abort', 1) WHERE id = ?", (id,))


def idle_container(home: Path, repo: Path, account: Path, *, engine: str, endpoint: str) -> Row | None:
    for row in _container_rows(home, idle=True):
        request, launch = json.loads(row["request"]), json.loads(row["launch"])
        if launch["engine"] != engine or launch["endpoint"] != endpoint:
            continue
        if _home.same_path(_home.resolve_directory(Path(request["repo"])), repo) and _home.same_path(_home.resolve_directory(Path(launch["fingerprint"][2])), account):
            return row
    return None


def verified_image(home: Path, tag: str, endpoint: str, engine: str) -> str | None:
    # Admission records the inspected image before the runner starts. Container cleanup leaves that evidence intact.
    with _transaction(home, create=False) as connection:
        if connection is None:
            return None
        row = connection.execute(
            "SELECT json_extract(launch, '$.image') AS image FROM dispatches"
            " WHERE json_extract(launch, '$.security') = 'contained' AND json_extract(launch, '$.tag') = ?"
            " AND json_extract(launch, '$.endpoint') = ? AND json_extract(launch, '$.engine') = ?"
            " ORDER BY requested_at DESC LIMIT 1",
            (tag, endpoint, engine),
        ).fetchone()
    return row["image"] if row is not None and isinstance(row["image"], str) else None


def claim_idle_container(home: Path, previous: str, id: str, owner: Owner) -> bool:
    # The caller holds the container lock. Record the ID only after running inspection passes.
    with _transaction(home) as connection:
        assert connection is not None
        row = connection.execute("SELECT launch FROM dispatches WHERE id = ? AND json_extract(launch, '$.container_idle') IS NOT NULL", (previous,)).fetchone()
        if row is None:
            return False
        moved = connection.execute(
            "UPDATE dispatches SET launch = json_set(launch, '$.container_pending', 1, '$.container_owner', ?) WHERE id = ? AND state = 'running'",
            (owner.token, id),
        )
        if not moved.rowcount:
            raise DispatchError("the runner no longer holds the Contained dispatch")
        connection.execute("UPDATE dispatches SET launch = json_remove(launch, '$.container_idle') WHERE id = ?", (previous,))
        return True


def leave_idle(home: Path, id: str) -> None:
    # The caller holds the container lock and has stopped the cleaned container.
    with _transaction(home) as connection:
        assert connection is not None
        moved = connection.execute(
            "UPDATE dispatches SET launch = json_set(json_remove(launch, '$.container_pending'), '$.container_idle', ?) "
            "WHERE id = ? AND json_extract(launch, '$.remote') = 'cleanup' AND json_extract(launch, '$.container_pending') = 1",
            (int(psutil.boot_time()), id),
        )
        if not moved.rowcount:
            raise DispatchError("the runner no longer holds the Contained dispatch")


def _remove_container(home: Path, id: str, owner: Owner) -> None:
    with owner.lock(home):
        remove_owned_container(home, id, owner)


def remove_owned_container(home: Path, id: str, owner: Owner) -> None:
    row = get(home, id)
    if row is not None and json.loads(row["launch"]).get("container_pending"):
        owner.remove()
        _clear_container_pending(home, id)


def remove_idle_container(home: Path, id: str, owner: Owner) -> bool:
    row = get(home, id)
    if row is None or json.loads(row["launch"]).get("container_idle") is None:
        return False
    owner.remove()
    return _clear_container_pending(home, id)


def stop_idle_container(home: Path, id: str) -> str:
    row = get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    launch = json.loads(row["launch"])
    if launch.get("container_idle") is not None:
        try:
            owner = Owner.from_launch(launch)
            with owner.lock(home, timeout=5):
                if remove_idle_container(home, id, owner):
                    return f"stopped: idle Contained container for dispatch {id}"
        except (OSError, SecurityError, Timeout, ValueError) as error:
            raise DispatchError(f"dispatch {id}: Docker has not confirmed removal of the idle Contained container. {FORGET_CONTAINER_HINT.format(id=id)}") from error
    elif launch.get("container_pending"):
        raise DispatchError(f"dispatch {id}: wait until the Contained run and its cleanup finish")
    return f"skip: idle Contained container for dispatch {id} (already stopped)"


def stop_idle_containers(home: Path) -> None:
    for row in _container_rows(home, idle=True):
        stop_idle_container(home, row["id"])


def _clear_container_pending(home: Path, id: str) -> bool:
    with _transaction(home) as connection:
        assert connection is not None
        cleared = connection.execute(
            "UPDATE dispatches SET launch = json_remove(launch, '$.container_pending', '$.container_idle') WHERE id = ? AND "
            "(json_extract(launch, '$.container_pending') = 1 OR json_extract(launch, '$.container_idle') IS NOT NULL)",
            (id,),
        )
    return cleared.rowcount == 1


def forget_container(home: Path, id: str) -> str:
    # The owner has confirmed engine loss. Reconcile process state without contacting Docker.
    reconcile(home, recover_contained=False)
    row = get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    launch = json.loads(row["launch"])
    if launch.get("container_pending") or launch.get("container_idle") is not None:
        if row["state"] not in TERMINAL or not _runner_gone(row["runner_pid"], row["runner_started"]):
            raise DispatchError(f"dispatch {id}: wait until the runner has stopped")
        try:
            with Owner.from_launch(launch).lock(home):
                if _clear_container_pending(home, id):
                    return f"cleared: container cleanup for dispatch {id}"
        except Timeout:
            raise DispatchError(f"dispatch {id}: container startup or cleanup is still in progress") from None
        except SecurityError as error:
            raise DispatchError(str(error)) from error
    return f"skip: container cleanup for dispatch {id} (already cleared)"


def pending_containers(home: Path) -> list[Row]:
    return _container_rows(home, idle=False)


def _container_rows(home: Path, *, idle: bool) -> list[Row]:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return []
        return connection.execute(
            "SELECT id, request, launch, state FROM dispatches WHERE "
            "CASE WHEN ? THEN json_extract(launch, '$.container_idle') IS NOT NULL ELSE json_extract(launch, '$.container_pending') = 1 END ORDER BY requested_at",
            (idle,),
        ).fetchall()


def _recover_containers(home: Path, dispatch_id: str | None) -> None:
    for row in pending_containers(home):
        launch = json.loads(row["launch"])
        if row["state"] in TERMINAL and not launch.get("remote") and (dispatch_id is None or row["id"] == dispatch_id):
            try:
                _remove_container(home, row["id"], Owner.from_launch(launch))
            except (OSError, SecurityError, Timeout, ValueError):
                # An in-flight up or an unavailable daemon keeps the account reserved.
                continue


# Process probes run outside the write transaction; each update names the state, PID and creation time it read.
def reconcile(home: Path, *, after_update_stop: bool = False, recover_contained: bool = True, dispatch_id: str | None = None) -> None:
    with _transaction(home, create=False) as connection:
        if connection is None:
            return
        candidates = connection.execute(
            "SELECT id, state, runner_pid, runner_started FROM dispatches WHERE state = 'running' OR (state = 'starting' AND claim_by < ?)",
            (time.time(),),
        ).fetchall()
    expired_or_gone = [row for row in candidates if row["state"] == "starting" or _runner_gone(row["runner_pid"], row["runner_started"])]
    with _transaction(home) as connection:
        assert connection is not None
        now = time.time()
        stopping = _stop_event.stop_raised(home)
        for row in expired_or_gone:
            # Let an updater record the outcome of a process it ends.
            if stopping and row["runner_pid"] is not None and not after_update_stop:
                continue
            outcome = ("failed", "runner did not claim in time") if row["state"] == "starting" else ("lost", None)
            connection.execute(
                "UPDATE dispatches SET state = ?, reason = CASE WHEN state = 'running' AND json_extract(launch, '$.remote') IS NOT NULL "
                "THEN 'the host runner ended; legion collect ' || id || COALESCE('. ' || reason, '') ELSE COALESCE(?, reason) END, ended_at = ?, "
                "launch = CASE WHEN state = 'starting' THEN json_remove(launch, '$.remote') ELSE launch END "
                "WHERE id = ? AND state = ? AND runner_pid IS ? AND runner_started IS ?",
                (*outcome, now, row["id"], row["state"], row["runner_pid"], row["runner_started"]),
            )
    if recover_contained:
        _recover_containers(home, dispatch_id)


def close_dispatch(home: Path, id: str) -> str:
    reconcile(home, dispatch_id=id)
    with _transaction(home, create=False) as connection:
        row = connection.execute("SELECT state, closed_at, launch FROM dispatches WHERE id = ?", (id,)).fetchone() if connection is not None else None
        if row is None:
            raise DispatchError(f"unknown dispatch {id}")
        launch = json.loads(row["launch"])
        if launch.get("remote"):
            location = f" on worker {launch['worker']}" if "worker" in launch else ""
            raise DispatchError(f"dispatch {id} still has a result to settle{location}; run legion collect {id}.")
        if row["state"] in ACTIVE:
            raise DispatchError(f"dispatch {id} is still {row['state']}")
        if launch.get("container_pending"):
            hint = FORGET_CONTAINER_HINT.format(id=id)
            raise DispatchError(f"dispatch {id} is waiting for Docker to confirm container removal. Retry after startup or recovery of the same engine. Otherwise, {hint}.")
        if row["closed_at"] is not None:
            return f"skip: dispatch {id} (already closed)"
        if (directory := launch.get("attachment_directory")) is not None:
            try:
                _attachments.remove(home, directory)
            except _attachments.AttachmentError as error:
                raise DispatchError(str(error)) from None
        assert connection is not None
        connection.execute("UPDATE dispatches SET closed_at = ? WHERE id = ?", (time.time(), id))
    return f"closed: dispatch {id}"


# An absent, reused or zombie process counts as gone. Other probe failures leave the row active.
def cleaning(row: Row) -> bool:
    return json.loads(row["launch"]).get("remote") == "cleanup" and not _runner_gone(row["runner_pid"], row["runner_started"])


def _runner_gone(pid: int | None, started: float | None) -> bool:
    if pid is None or started is None:
        return True
    try:
        runner = psutil.Process(pid)
        return runner.create_time() != started or runner.status() == psutil.STATUS_ZOMBIE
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
