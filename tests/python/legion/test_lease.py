import json
import multiprocessing
import os
import socket
import subprocess
import sys
import time
from datetime import timedelta
from multiprocessing.synchronize import Barrier, Event
from pathlib import Path
from typing import Optional

import psutil
import pytest
from filelock import FileLock, Timeout
from lease_fakes import register_launch, write_lease

from legion.services.repository import _lease
from legion.services.repository._lease import (
    Lease,
    LeaseError,
    lease_path,
    release,
    state,
    take,
)
from legion.core._lease_record import round_trip
from legion.core._process import process_started_at

REPO_ROOT = Path(__file__).resolve().parents[3]
DEAD_PID = 99_999_999


def make_old(path: Path) -> None:
    old = time.time() - 300
    os.utime(path, (old, old))


@pytest.fixture
def launched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    launch_id = register_launch(tmp_path)
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    return launch_id


# Lease ownership and state


def test_take_uses_the_launched_client(tmp_path: Path, launched: str) -> None:
    assert take(tmp_path, tmp_path) == "lease taken"
    current = state(tmp_path)
    assert current.state == "held"
    assert current.lease is not None
    assert (current.lease.pid, current.lease.launch_id) == (os.getpid(), launched)
    assert current.lease.process_started_at is not None
    assert current.lease.host == socket.gethostname()
    assert release(tmp_path) == "lease released"
    assert not lease_path(tmp_path).exists()


def test_client_survives_lost_wrapper_registration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    client = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        launch = register_launch(tmp_path, pid=client.pid)
        monkeypatch.setenv("LEGION_LAUNCH_ID", launch)
        assert take(tmp_path, tmp_path) == "lease taken"
        (tmp_path / ".legion/run" / f"{launch}.launch").unlink()
        assert state(tmp_path).state == "held"
        monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path))
        with pytest.raises(LeaseError, match="lease held"):
            take(tmp_path, tmp_path)
    finally:
        client.communicate(timeout=10)
    assert state(tmp_path).state == "stale"
    assert take(tmp_path, tmp_path) == "lease taken"


def test_denied_client_query_keeps_lease_held(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launched: str) -> None:
    assert take(tmp_path, tmp_path) == "lease taken"

    def denied(process: psutil.Process) -> float:
        raise psutil.AccessDenied(process.pid)

    monkeypatch.setattr(psutil.Process, "create_time", denied)
    current = state(tmp_path)
    assert current.state == "held"
    assert current.lease is not None
    assert current.lease.launch_id == launched
    assert release(tmp_path) == "lease released"


@pytest.mark.parametrize("host", [socket.gethostname(), "fixture-foreign-host"])
@pytest.mark.parametrize("missing", ["processStartedAt", "pid", "host"])
def test_incomplete_older_lease_keeps_foreign_host_protection(tmp_path: Path, host: str, missing: str) -> None:
    fields: dict[str, object] = {"host": host, missing: None}
    write_lease(tmp_path, **fields)
    assert state(tmp_path).state == ("foreign" if host == "fixture-foreign-host" and missing != "host" else "stale")


def test_foreign_host_and_host_case(tmp_path: Path) -> None:
    write_lease(tmp_path, host="fixture-foreign-host")
    assert state(tmp_path).state == "foreign"
    write_lease(tmp_path, host=socket.gethostname().swapcase())
    assert state(tmp_path).state == "held"


def test_reused_pid_with_another_start_time_is_stale_and_cannot_be_released(tmp_path: Path) -> None:
    started = process_started_at(os.getpid())
    assert started is not None
    path = write_lease(tmp_path, processStartedAt=round_trip(started - timedelta(seconds=1)) + "Z")
    assert state(tmp_path).state == "stale"
    with pytest.raises(LeaseError, match="belongs to another session"):
        release(tmp_path, process_id=os.getpid())
    assert path.exists()


@pytest.mark.usefixtures("launched")
def test_take_twice_skips_and_others_cannot_release(tmp_path: Path) -> None:
    write_lease(tmp_path, pid=DEAD_PID)
    assert state(tmp_path).state == "stale"
    assert take(tmp_path, tmp_path, process_id=os.getpid()) == "lease taken"
    assert state(tmp_path).state == "held"
    assert take(tmp_path, tmp_path, process_id=os.getpid()).startswith("skip:")
    with pytest.raises(LeaseError):
        release(tmp_path, process_id=DEAD_PID)
    assert lease_path(tmp_path).exists()
    assert release(tmp_path, process_id=os.getpid()) == "lease released"
    assert not lease_path(tmp_path).exists()
    assert release(tmp_path, process_id=os.getpid()).startswith("skip:")


@pytest.mark.usefixtures("launched")
def test_written_lock_uses_powershell_field_names_and_formats(tmp_path: Path) -> None:
    take(tmp_path, tmp_path, process_id=os.getpid())
    text = lease_path(tmp_path).read_text(encoding="utf-8")
    assert text.endswith("\n")
    data = json.loads(text)
    assert set(data) == {"tool", "account", "pid", "processStartedAt", "host", "startedAt", "launchId"}
    assert data["pid"] == os.getpid()
    # .NET round-trip format: seven fraction digits; a UTC DateTime ends in Z, a DateTimeOffset in +00:00.
    assert len(data["processStartedAt"]) == len("2026-11-18T10:00:00.0000000Z")
    assert data["processStartedAt"].endswith("Z")
    assert len(data["startedAt"]) == len("2026-11-18T10:00:00.0000000+00:00")
    assert data["startedAt"].endswith("+00:00")


@pytest.mark.skipif(sys.platform == "win32", reason="zombie processes exist on Linux and macOS only")
def test_zombie_owner_is_stale(tmp_path: Path) -> None:
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.buffer.read(1)"], stdin=subprocess.PIPE)
    try:
        started = process_started_at(child.pid)
        assert started is not None
        write_lease(tmp_path, pid=child.pid, processStartedAt=round_trip(started) + "Z")
        assert child.stdin is not None
        child.stdin.close()
        deadline = time.monotonic() + 60
        while process_started_at(child.pid) is not None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert state(tmp_path).state == "stale"
    finally:
        if process_started_at(child.pid) is not None:
            child.kill()
        child.wait()


# Concurrent lease acquisition and takeover


@pytest.mark.usefixtures("launched")
def test_lock_being_written_is_held_then_stale_when_old(tmp_path: Path) -> None:
    path = lease_path(tmp_path)
    path.parent.mkdir(parents=True)
    for partial in ("", '{"tool":"co'):
        path.write_text(partial, encoding="utf-8")
        current = state(tmp_path)
        assert (current.state, current.lease) == ("held", None)
        with pytest.raises(LeaseError, match="being written or cannot be read; retry"):
            take(tmp_path, tmp_path)
        make_old(path)
        assert state(tmp_path).state == "stale"


def racer(repo: str, account: str, start: Barrier, done: Event, results: "multiprocessing.Queue[str]") -> None:
    os.environ["LEGION_LAUNCH_ID"] = register_launch(Path(repo), account=account)
    start.wait()
    try:
        take(Path(repo), Path(repo))
        results.put("won")
    except LeaseError as error:
        results.put(f"lost: {error}")
    except Exception as error:  # Report it, so the test shows the cause instead of waiting for a dead racer.
        results.put(f"failed: {error!r}")
    # Stay alive so the winner's lease is held while the others check it.
    done.wait(30)


def run_racers(repo: Path, count: int) -> list[str]:
    context = multiprocessing.get_context("spawn")
    start, done, results = context.Barrier(count), context.Event(), context.Queue()
    processes = [context.Process(target=racer, args=(str(repo), f"racer{index}", start, done, results)) for index in range(count)]
    for process in processes:
        process.start()
    try:
        return [results.get(timeout=60) for _ in processes]
    finally:
        done.set()
        for process in processes:
            process.join(30)


@pytest.mark.parametrize("stale", [False, True])
def test_only_one_concurrent_take_wins(tmp_path: Path, stale: bool) -> None:
    if stale:
        write_lease(tmp_path, account="dead", pid=DEAD_PID, processStartedAt="2026-11-18T08:00:00Z")
    outcomes = run_racers(tmp_path, 5)
    assert outcomes.count("won") == 1, outcomes
    saved = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert saved["host"] == socket.gethostname()
    # Every racer has exited, so the lock it left is stale.
    assert state(tmp_path).state == "stale"


def hold_guard(repo: str, held: Event) -> None:
    with FileLock(f"{lease_path(Path(repo))}.takeover", timeout=0):
        held.set()
        time.sleep(120)  # The test ends the paused holder without cleanup.


# A paused holder keeps the guard however old the file is; the OS frees it when the holder exits.
@pytest.mark.usefixtures("launched")
def test_paused_guard_holder_blocks_takeover_and_release_until_it_exits(tmp_path: Path) -> None:
    write_lease(tmp_path, pid=DEAD_PID)
    context = multiprocessing.get_context("spawn")
    held = context.Event()
    holder = context.Process(target=hold_guard, args=(str(tmp_path), held))
    holder.start()
    try:
        assert held.wait(60)
        guard = Path(f"{lease_path(tmp_path)}.takeover")
        old = time.time() - 600
        os.utime(guard, (old, old))
        with pytest.raises(LeaseError, match="change in progress"):
            take(tmp_path, tmp_path, process_id=os.getpid())
        assert json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))["pid"] == DEAD_PID
        with pytest.raises(LeaseError, match="change in progress"):
            release(tmp_path, process_id=DEAD_PID)
    finally:
        holder.kill()
        holder.join(30)
    assert take(tmp_path, tmp_path, process_id=os.getpid()) == "lease taken"
    assert release(tmp_path, process_id=os.getpid()) == "lease released"


def paused_taker(repo: str, created: Event, resume: Event, results: "multiprocessing.Queue[str]") -> None:
    os.environ["LEGION_LAUNCH_ID"] = register_launch(Path(repo), account="first")
    real_to_json = Lease.to_json

    # The lock file exists now; its record is not written yet.
    def paused_to_json(lease: Lease) -> str:
        created.set()
        resume.wait(60)
        return real_to_json(lease)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Lease, "to_json", paused_to_json)
        try:
            results.put(take(Path(repo), Path(repo)))
        except LeaseError as error:
            results.put(f"lost: {error}")


# A taker paused between creating the lock and writing it keeps the guard, so an old empty lock is not taken.
def test_taker_paused_between_create_and_write_keeps_the_lease(tmp_path: Path) -> None:
    context = multiprocessing.get_context("spawn")
    created, resume, results = context.Event(), context.Event(), context.Queue()
    first = context.Process(target=paused_taker, args=(str(tmp_path), created, resume, results))
    first.start()
    try:
        assert created.wait(60)
        make_old(lease_path(tmp_path))
        with pytest.raises(LeaseError, match="change in progress in another session; retry"):
            take(tmp_path, tmp_path)
        resume.set()
        assert results.get(timeout=60) == "lease taken"
    finally:
        resume.set()
        first.join(30)
    assert json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))["account"] == "first"


# Only a lock that was read and is not a lease can age into stale; one that cannot be read is never taken over.
@pytest.mark.usefixtures("launched")
def test_old_lock_that_cannot_be_read_is_not_taken(tmp_path: Path) -> None:
    path = write_lease(tmp_path, pid=DEAD_PID)
    make_old(path)
    real_read_text = Path.read_text

    def refused(target: Path, encoding: Optional[str] = None, errors: Optional[str] = None) -> str:
        if target == path:
            raise PermissionError(13, "Permission denied")
        return real_read_text(target, encoding, errors)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "read_text", refused)
        patch.setattr(_lease, "RETRY_PAUSE_SECONDS", 0)
        assert (state(tmp_path).state, state(tmp_path).lease) == ("held", None)
        with pytest.raises(LeaseError, match="cannot be read; retry, or check its permissions"):
            take(tmp_path, tmp_path, process_id=os.getpid())
    assert json.loads(path.read_text(encoding="utf-8"))["pid"] == DEAD_PID


# The lock is read directly: an error while checking that it exists cannot skip the read-error handling.
def test_state_does_not_depend_on_an_existence_check(tmp_path: Path) -> None:
    write_lease(tmp_path)

    def denied(_target: Path, **_options: object) -> bool:
        raise PermissionError(13, "Permission denied")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(Path, "exists", denied)
        assert state(tmp_path).state == "held"


# On Windows a lock another process has open cannot be removed; the change fails with a retry message.
@pytest.fixture
def lease_in_use(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = lease_path(tmp_path)
    real_unlink = Path.unlink

    def busy_unlink(target: Path, missing_ok: bool = False) -> None:
        if target == path:
            raise PermissionError(32, "The process cannot access the file because it is being used by another process")
        real_unlink(target, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", busy_unlink)
    monkeypatch.setattr(_lease, "RETRY_PAUSE_SECONDS", 0)
    return path


@pytest.mark.usefixtures("launched")
def test_takeover_of_a_lock_in_use_asks_to_retry(tmp_path: Path, lease_in_use: Path) -> None:
    write_lease(tmp_path, pid=DEAD_PID)
    with pytest.raises(LeaseError, match="takeover in progress in another session; retry"):
        take(tmp_path, tmp_path, process_id=os.getpid())
    assert json.loads(lease_in_use.read_text(encoding="utf-8"))["pid"] == DEAD_PID
    with FileLock(f"{lease_in_use}.takeover", timeout=0):
        pass


def test_release_of_a_lock_in_use_asks_to_retry(tmp_path: Path, lease_in_use: Path, launched: str) -> None:
    write_lease(tmp_path, tool="claude", launchId=launched)
    with pytest.raises(LeaseError, match="change in progress in another session; retry"):
        release(tmp_path, process_id=os.getpid())
    assert lease_in_use.exists()


@pytest.mark.usefixtures("launched")
def test_take_keeps_an_os_error_from_inside_the_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_repo: Path) -> _lease.LeaseState:
        raise OSError("fixture read failure")

    with monkeypatch.context() as patch:
        patch.setattr(_lease, "state", fail)
        with pytest.raises(OSError, match="fixture read failure"):
            take(tmp_path, tmp_path, process_id=os.getpid())
    assert take(tmp_path, tmp_path, process_id=os.getpid()) == "lease taken"


# Release boundary races


class Contender:
    # Tries to replace the lock through the takeover guard at the release boundaries.

    def __init__(self, repo: Path) -> None:
        self.path = lease_path(repo)
        self.events: list[str] = []

    def attempt(self, boundary: str) -> None:
        try:
            with FileLock(f"{self.path}.takeover", timeout=0):
                self.path.write_text('{"account":"successor","pid":99999999,"host":"fixture","startedAt":"replacement"}', encoding="utf-8")
                self.events.append(f"{boundary}:admitted")
        except Timeout:
            self.events.append(f"{boundary}:blocked")


@pytest.fixture
def contender(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Contender:
    watcher = Contender(tmp_path)
    real_state, real_unlink = _lease.state, Path.unlink

    def watched_state(repo: Path) -> _lease.LeaseState:
        current = real_state(repo)
        watcher.attempt("read")
        return current

    def watched_unlink(path: Path, missing_ok: bool = False) -> None:
        if path == watcher.path:
            watcher.attempt("remove")
        real_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(_lease, "state", watched_state)
    monkeypatch.setattr(Path, "unlink", watched_unlink)
    return watcher


def test_release_guards_its_read_and_removal(tmp_path: Path, contender: Contender, launched: str) -> None:
    write_lease(tmp_path, tool="claude", launchId=launched)
    assert release(tmp_path, process_id=os.getpid()) == "lease released"
    assert contender.events == ["read:blocked", "remove:blocked"]
    assert not contender.path.exists()


def test_release_retries_while_another_session_holds_the_guard(tmp_path: Path, contender: Contender) -> None:
    write_lease(tmp_path)
    with FileLock(f"{contender.path}.takeover", timeout=0), pytest.raises(LeaseError, match="change in progress"):
        release(tmp_path, process_id=os.getpid())
    assert json.loads(contender.path.read_text(encoding="utf-8"))["account"] == "owner"
    assert contender.events == []


def test_release_rejects_ownership_changed_before_its_read(tmp_path: Path, contender: Contender) -> None:
    write_lease(tmp_path, pid=DEAD_PID)
    with pytest.raises(LeaseError, match="belongs to another session"):
        release(tmp_path, process_id=os.getpid())
    assert json.loads(contender.path.read_text(encoding="utf-8"))["pid"] == DEAD_PID


# Session ownership


@pytest.mark.parametrize(
    ("tool", "thread", "expected"),
    [("codex", "fixture-thread", "fixture-thread"), ("claude", "fixture-thread", None)],
)
def test_codex_lease_records_its_thread(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, thread: str, expected: Optional[str]) -> None:
    monkeypatch.setenv("CODEX_THREAD_ID", thread)
    monkeypatch.setenv("LEGION_LAUNCH_ID", register_launch(tmp_path, tool, "codex-a"))
    take(tmp_path, tmp_path)
    data = json.loads(lease_path(tmp_path).read_text(encoding="utf-8"))
    assert data.get("session") == expected
    assert ("session" in data) == (expected is not None)
    current = state(tmp_path).lease
    assert current is not None
    assert current.session == expected


def test_from_json_rejects_wrong_types() -> None:
    assert Lease.from_json('{"pid": 7, "host": "h"}').pid == 7
    for text in ("[]", '{"pid": "7"}', '{"pid": true}', '{"host": 3}', '{"processStartedAt": "soon"}', "{"):
        with pytest.raises((ValueError, TypeError)):
            Lease.from_json(text)
