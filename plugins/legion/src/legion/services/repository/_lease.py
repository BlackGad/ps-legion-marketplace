# The overseer lease: one lock file per repository that names the session allowed to orchestrate.

import os
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Optional

from filelock import FileLock, Timeout

from legion.core._home import resolve_directory
from legion.core._launch_record import read_launch, requesting_launch_id
from legion.core._lease_record import (
    Lease,
    lease_path,
    same_host,
)
from legion.core._process import process_matches

State = Literal["free", "held", "stale", "foreign"]
# A lock that is not a lease yet was most likely just created by a session that is still writing it.
WRITE_GRACE_SECONDS = 10
# On Windows another process may have the lock open for a moment; wait this long between the few tries.
RETRY_PAUSE_SECONDS = 0.025


class LeaseError(Exception):
    pass


@dataclass(frozen=True)
class LeaseState:
    state: State
    lease: Optional[Lease]


def state(repo: Path) -> LeaseState:
    path = lease_path(repo)
    try:
        lease = Lease.from_json(_retry_sharing(lambda: path.read_text(encoding="utf-8-sig")))
    except FileNotFoundError:
        return LeaseState("free", None)
    except OSError:
        return LeaseState("held", None)  # Unreadable is not stale: the owner may be alive behind a sharing or permission error.
    except (ValueError, TypeError):  # Not a lease, including bytes that are not UTF-8.
        if _age_seconds(path) < WRITE_GRACE_SECONDS:
            return LeaseState("held", None)
        return LeaseState("stale", None)
    if lease.host and not same_host(lease.host):
        return LeaseState("foreign", lease)
    if not lease.host or lease.pid <= 0 or lease.process_started_at is None:
        return LeaseState("held" if lease.launch_id else "stale", lease)
    ended = not lease.shim and process_matches(lease.pid, lease.process_started_at) is False
    return LeaseState("stale" if ended else "held", lease)


def _is_holder(lease: Lease | None) -> bool:
    return bool(
        lease
        and lease.launch_id
        and same_host(lease.host)
        and lease.launch_id == requesting_launch_id()
        and (lease.tool != "codex" or (lease.session and lease.session == os.environ.get("CODEX_THREAD_ID")))
    )


def require_holder(repo: Path) -> Lease:
    current = state(repo)
    if current.state == "held" and current.lease is not None and _is_holder(current.lease):
        return current.lease
    raise LeaseError("Run self-update from the session holding the overseer lease")


def _check_options(lease: Lease, tool: str | None, account: str | None, pid: int | None) -> None:
    if (tool is not None and tool != lease.tool) or (account is not None and account != lease.account):
        raise LeaseError("the tool or account does not match this launch")
    if pid is not None and (lease.tool == "codex" or lease.shim or lease.pid != pid or lease.process_started_at is None or process_matches(pid, lease.process_started_at) is not True):
        raise LeaseError("cannot verify --process-id as this launch's client; omit it")


# Take the owner's lock; replace only a stale lease.
def take(repo: Path, home: Path, tool: str | None = None, account: str | None = None, process_id: int | None = None) -> str:
    path = lease_path(repo)
    with guard(repo):
        current = state(repo)
        found = current.lease
        if current.state == "held" and found is not None and _is_holder(found):
            _check_options(found, tool, account, process_id)
            return "skip: lease take (already done)"
        if current.state == "foreign" and found is not None:
            raise LeaseError(f"lease from host {found.host}; ask the owner")
        launch = read_launch(home, requesting_launch_id())
        if launch is None or not same_host(launch.host) or launch.pid <= 0 or launch.process_started_at is None:
            raise LeaseError("Start or resume this session through Legion to take the lease.")
        if not launch.shim and process_matches(launch.pid, launch.process_started_at) is False:
            raise LeaseError("Start or resume this session through Legion to take the lease.")
        thread = os.environ.get("CODEX_THREAD_ID") if launch.tool == "codex" else None
        if launch.tool == "codex" and not thread:
            raise LeaseError("Start or resume this Codex conversation through Legion to take the lease.")
        _check_options(launch, tool, account, process_id)
        if current.state == "held" and found is None:
            raise LeaseError("lease is being written or cannot be read; retry, or check its permissions")
        if current.state == "held" and found is not None:
            raise LeaseError(f"lease held by {found.tool} {found.account} since {found.started_at}")
        if current.state == "stale" and not _remove(path):
            raise LeaseError("lease takeover in progress in another session; retry")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "x", encoding="utf-8", newline="") as file:
                file.write(replace(launch, session=thread).to_json())
        except (FileExistsError, PermissionError):
            raise LeaseError("lease unavailable; retry takeover") from None
        return "lease taken"


# Release only this session's lease, including when its client's lifetime is uncertain.
def release(repo: Path, process_id: Optional[int] = None) -> str:
    path = lease_path(repo)
    if not path.exists():
        return "skip: lease release (already done)"
    with guard(repo) as guard_path:
        current = state(repo)
        if current.state == "free":
            return "skip: lease release (already done)"
        found = current.lease
        if found is not None and _is_holder(found):
            _check_options(found, None, None, process_id)
            if not _remove(path):
                raise LeaseError("lease change in progress in another session; retry")
            if os.name == "posix":
                # Unlink after removing the lease, while still holding the guard. FileLock
                # rejects the unlinked inode if a contender already had it open.
                with suppress(OSError):
                    guard_path.unlink(missing_ok=True)
            return "lease released"
        raise LeaseError("lease belongs to another session; cannot release it")


# A paused holder keeps the OS lock until it exits.
@contextmanager
def guard(repo: Path) -> Iterator[Path]:
    # Git keeps the guard available while dismiss removes .legion, including in a linked worktree.
    git_dir = repo / ".git"
    if git_dir.is_file():
        marker = git_dir.read_text(encoding="utf-8").strip()
        if marker.startswith("gitdir: "):
            git_dir = resolve_directory(repo / marker.removeprefix("gitdir: "))
    guard_path = (git_dir if git_dir.is_dir() else lease_path(repo).parent) / "overseer.lock.takeover"
    lock = FileLock(guard_path, timeout=0)
    try:
        guard_path.parent.mkdir(parents=True, exist_ok=True)
        lock.acquire()
    except (Timeout, OSError):
        raise LeaseError("lease change in progress in another session; retry") from None
    try:
        yield guard_path
    finally:
        lock.release()


# Windows may deny access while another session has the lease open.
def _retry_sharing[T](operation: Callable[[], T]) -> T:
    for _ in range(4):
        try:
            return operation()
        except PermissionError:
            time.sleep(RETRY_PAUSE_SECONDS)
    return operation()


def _remove(path: Path) -> bool:
    try:
        _retry_sharing(lambda: path.unlink(missing_ok=True))
    except PermissionError:
        return False
    return True


def _age_seconds(path: Path) -> float:
    try:
        return time.time() - path.stat().st_mtime
    except OSError:
        return float("inf")


# The live session that holds the lease, unless it is the caller; None when the lease is free, stale or the caller's own.
def other_holder(repo: Path) -> Optional[str]:
    current = state(repo)
    if current.state not in ("held", "foreign"):
        return None
    found = current.lease
    if found is None:
        return "an unreadable lease"
    if _is_holder(found):
        return None
    if current.state == "foreign":
        return f"host {found.host}"
    return f"{found.tool} {found.account} since {found.started_at}"
