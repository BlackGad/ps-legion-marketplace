# Every long-lived legion process (each `legion mcp` server, each `legion run` wrapper) registers a file holding its process id
# in <home>/.legion/run/. An update or a full uninstall writes the stop file there; each registered process sees it within
# a second and exits, so uv can replace legion's files. Only the standard library and psutil are used.

import contextlib
import os
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import psutil

from legion.core import _process
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe, run_folder

STOP_FILE = "stop"
CODEX_LAUNCH_ENV = "LEGION_CODEX_LAUNCH"
CHECK_SECONDS = 1.0
WAIT_SECONDS = 30.0
# A stop file this old is the leftover of an update that died; it no longer stops anything.
STOP_VALID_SECONDS = 600.0


@dataclass(frozen=True)
class AccountLaunch:
    process: psutil.Process
    tool: str
    account: str
    codex_id: str | None
    resume_key: str | None

    @property
    def started_at(self) -> datetime:
        return datetime.fromtimestamp(self.process.create_time(), UTC)


def stop_path(home: Path) -> Path:
    return run_folder(home) / STOP_FILE


def stop_raised(home: Path, *, pid: int | None = None) -> bool:
    path = stop_path(home)
    try:
        if time.time() - path.stat().st_mtime >= STOP_VALID_SECONDS:
            return False
        return pid is None or str(pid).encode("ascii") not in path.read_bytes().split()[1:]
    except OSError:
        return False


# Registers this process until the block ends and calls `on_stop` once from a helper thread when the stop file appears.
@contextlib.contextmanager
def registered(
    home: Path,
    on_stop: Callable[[], None],
    *,
    wait_for_stop: bool = False,
    account: tuple[str, str] | tuple[str, str, Literal["member"]] | None = None,
    codex_launch_id: str | None = None,
    resume_key: str = "",
) -> Iterator[None]:
    pid = os.getpid()
    registration = run_folder(home) / f"{pid}.pid"
    contents = [str(pid), *(account or ())]
    if codex_launch_id is not None:
        contents.append(codex_launch_id)
    if resume_key:
        contents.append(f"resume:{resume_key}")
    # Written whole, so a reader never sees an empty file.
    atomic_write_bytes(registration, "\n".join(contents).encode("utf-8"), keep_mode=False)
    finished = threading.Event()

    def watch() -> None:
        while not finished.wait(CHECK_SECONDS):
            if stop_raised(home, pid=pid):
                on_stop()
                return

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield
    finally:
        finished.set()
        if wait_for_stop:
            watcher.join()
        registration.unlink(missing_ok=True)


def account_launch(home: Path, pid: int) -> AccountLaunch | None:
    registration = run_folder(home) / f"{pid}.pid"
    if owner_path_safe(registration, home) and (entry := _read_registration(registration)):
        process, lines = entry
        if len(lines) >= 3 and all(lines[1:3]):
            codex_id = next((line for line in lines[3:] if line.startswith(f"{pid}:")), None)
            resume_key = next((line.removeprefix("resume:") for line in lines[3:] if line.startswith("resume:")), None)
            return AccountLaunch(process, lines[1], lines[2], codex_id, resume_key)
    return None


def codex_launch_override(launch_id: str) -> str:
    return f"shell_environment_policy.set.{CODEX_LAUNCH_ENV}='{launch_id}'"


def session_launch(home: Path) -> AccountLaunch | None:
    launch_id = os.environ.get(CODEX_LAUNCH_ENV, "")
    pid, separator, nonce = launch_id.partition(":")
    if pid.isascii() and pid.isdecimal() and len(pid) <= 10 and separator and nonce:
        launch = account_launch(home, int(pid))
        if launch is not None and launch.tool == "codex" and launch.codex_id == launch_id:
            return launch
    # In a Codex shell, ancestry can point to the shared server's original client.
    # A nested Legion launcher clears both Codex variables for its own child.
    if not launch_id and not os.environ.get("CODEX_THREAD_ID"):
        for ancestor in _process.ancestors(os.getpid()):
            if (launch := account_launch(home, ancestor.pid)) and _process.same_start_time(launch.started_at, ancestor.started_at):
                return launch if launch.tool != "codex" else None
    return None


def running_members(home: Path) -> Counter[tuple[str, str]]:
    counts: Counter[tuple[str, str]] = Counter()
    for registration in run_folder(home).glob("*.pid"):
        if owner_path_safe(registration, home) and (entry := _read_registration(registration)):
            _, lines = entry
            if len(lines) == 4 and lines[3] == "member":
                counts[lines[1], lines[2]] += 1
    return counts


def raise_stop(home: Path, protected: set[int] | None = None) -> None:
    # Store the exclusions for the entire handover, including after the updater exits.
    contents = "\n".join(map(str, [os.getpid(), *sorted(protected or ())]))
    atomic_write_bytes(stop_path(home), contents.encode("ascii"), keep_mode=False)


def clear_stop(home: Path) -> None:
    stop_path(home).unlink(missing_ok=True)


def _read_registration(registration: Path) -> tuple[psutil.Process, list[str]] | None:
    try:
        lines = registration.read_text(encoding="utf-8").splitlines()
        pid = int(lines[0])
        if pid > 0 and registration.stem == str(pid):
            written = datetime.fromtimestamp(registration.stat().st_mtime, UTC)
            process = psutil.Process(pid)
            started = datetime.fromtimestamp(process.create_time(), UTC)
            if (started <= written or _process.same_start_time(started, written)) and still_running(process):
                return process, lines
    except (OSError, ValueError, IndexError, OverflowError, psutil.Error):
        pass
    return None


# The registration of a dead process or a reused pid is removed.
def _registered_processes(home: Path, *, discard_stale: bool = True) -> list[psutil.Process]:
    alive: list[psutil.Process] = []
    for registration in sorted(run_folder(home).glob("*.pid")):
        if entry := _read_registration(registration):
            alive.append(entry[0])
        elif discard_stale:
            # On Windows a process can be deleting its own registration at the same time.
            with contextlib.suppress(PermissionError):
                registration.unlink(missing_ok=True)
    return alive


def running(home: Path) -> list[int]:
    return [process.pid for process in _registered_processes(home)]


def has_registered_ancestor(home: Path, *, pid: int | None = None) -> bool:
    if not owner_path_safe(run_folder(home), home):
        return False
    ancestors = {process.pid for process in _process.ancestors(os.getpid() if pid is None else pid)}
    return any(process.pid in ancestors for process in _registered_processes(home, discard_stale=False))


def still_running(process: psutil.Process) -> bool:
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.AccessDenied:
        return True


def _stop_targets(registered: list[psutil.Process], protected: set[int]) -> set[psutil.Process]:
    targets = {process for process in registered if process.pid not in protected}
    if sys.platform != "win32":
        return targets
    # Snapshot launchers before shutdown: legion.exe can still lock the tool after Python exits.
    for process in tuple(targets):
        with contextlib.suppress(psutil.Error):
            for parent in process.parents():
                name = parent.name().lower()
                if name == "legion.exe":
                    if parent.pid not in protected:
                        targets.add(parent)
                    break
                if not name.startswith("python"):
                    break
    return targets


# Keep waiting for processes that remove their registration while shutting down.
def stop_all(home: Path, timeout: float = WAIT_SECONDS, poll: float = 0.2, *, updating: bool = False) -> list[int]:
    caller = os.getpid()
    ancestors = {process.pid for process in _process.ancestors(caller)}
    protected = {caller, *ancestors}
    registered_processes = _registered_processes(home)
    alive = _stop_targets(registered_processes, protected)
    raise_stop(home, protected)
    deadline = time.monotonic() + timeout
    registered_processes += _registered_processes(home)
    while True:
        if updating and ancestors.intersection(process.pid for process in registered_processes):
            print("Restart this session after the legion update.", file=sys.stderr, flush=True)
            updating = False
        alive.update(_stop_targets(registered_processes, protected))
        if not alive:
            return []
        while alive:
            alive = {process for process in alive if still_running(process)}
            remaining = deadline - time.monotonic()
            if remaining <= 0 and alive:
                return sorted(process.pid for process in alive)
            if alive:
                time.sleep(min(poll, remaining))
        registered_processes = _registered_processes(home)
