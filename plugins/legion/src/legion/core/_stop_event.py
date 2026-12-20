# Every long-lived legion process (each `legion mcp` server, each `legion run` wrapper) registers a file holding its process id
# in <home>/.legion/run/. An update or a full uninstall writes the stop file there; each registered process sees it within
# a second and exits, so uv can replace legion's files.

import contextlib
import os
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from typing import Literal

import psutil
from filelock import FileLock

from legion.core import _process
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    guardians_lock,
    owner_path_safe,
    repo_key,
    resolve_directory,
    run_folder,
    same_path,
)
from legion.core._launch_record import (
    LAUNCH_ID_PATTERN,
    GuardianLaunch,
    is_member,
    publish_handoff,
    read_guardian_launch,
)

STOP_FILE = "stop"
CHECK_SECONDS = 1.0
WAIT_SECONDS = 30.0
# A stop file this old is the leftover of an update that died; it no longer stops anything.
STOP_VALID_SECONDS = 600.0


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


@contextlib.contextmanager
def registered(
    home: Path,
    on_stop: Callable[[], None] | None = None,
    *,
    wait_for_stop: bool = False,
    account: tuple[str, str] | tuple[str, str, Literal["member"]] | None = None,
    launch_id: str = "",
    guardian: str = "",
    repo: str = "",
) -> Iterator[None]:
    pid = os.getpid()
    registration = run_folder(home) / f"{pid}.pid"
    # Written whole, so a reader never sees an empty file.
    contents = "\n".join((str(pid), *(account or ())))
    if launch_id:
        contents += f"\n{launch_id}"
    if guardian:
        contents += f"\n{guardian}\n{repo}"
    atomic_write_bytes(registration, contents.encode("utf-8"), keep_mode=False)
    try:
        with watching(home, on_stop, wait_for_stop=wait_for_stop) if on_stop else contextlib.nullcontext():
            yield
    finally:
        registration.unlink(missing_ok=True)


# Calls `on_stop` once from a helper thread when the stop file appears.
@contextlib.contextmanager
def watching(home: Path, on_stop: Callable[[], None], *, wait_for_stop: bool) -> Iterator[None]:
    pid = os.getpid()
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


def running_members(home: Path) -> Counter[tuple[str, str]]:
    counts: Counter[tuple[str, str]] = Counter()
    for _, lines in _live_registrations(home):
        if len(lines) >= 4 and lines[3] == "member":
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


def _live_registrations(home: Path) -> Iterator[tuple[psutil.Process, list[str]]]:
    for registration in run_folder(home).glob("*.pid"):
        if owner_path_safe(registration, home) and (entry := _read_registration(registration)):
            yield entry


def awake_launches(home: Path) -> Iterator[tuple[str, str, str]]:
    for _, lines in _live_registrations(home):
        if len(lines) == 6 and lines[3] != "member":
            yield lines[4], lines[5], lines[3]


def awake_guardians(home: Path) -> Iterator[tuple[str, str]]:
    for guardian, repo, _ in awake_launches(home):
        yield guardian, repo


def guardian_registration(home: Path, launch_id: str, *, account: str | None = None) -> tuple[psutil.Process, str, str, str] | None:
    if not launch_id or launch_id == "member":
        return None
    for process, lines in _live_registrations(home):
        if len(lines) == 6 and lines[3] == launch_id and (account is None or lines[2] == account):
            return process, lines[1], lines[4], lines[5]
    return None


def handoff_launcher(home: Path, launch: GuardianLaunch) -> _process.ProcessInfo | None:
    registration = guardian_registration(home, launch.launch_id, account=launch.account)
    if registration and registration[1:] == (launch.tool, launch.guardian, repo_key(launch.repo)):
        return _process.process_info(registration[0].pid)
    return None


def _handoffs(home: Path) -> Iterator[GuardianLaunch]:
    if not owner_path_safe(run_folder(home), home) or stop_raised(home) or is_member(os.environ):
        return
    for path in run_folder(home).glob("*.launch"):
        launch = read_guardian_launch(home, path.stem, include_handoff=True)
        if launch is None or (state := launch.handoff) is None:
            continue
        launcher = handoff_launcher(home, launch)
        if launcher and _process.matches_process(launcher, int(state["launcherPid"]), datetime.fromisoformat(str(state["launcherStartedAt"]))):
            yield launch


def _bound_to(launch: GuardianLaunch, engine: _process.ProcessInfo) -> bool:
    state = launch.handoff
    return state is not None and "enginePid" in state and _process.matches_process(engine, int(state["enginePid"]), datetime.fromisoformat(str(state["engineStartedAt"])))


def lookup_handoff(home: Path, repo: Path, engine: _process.ProcessInfo) -> GuardianLaunch | None:
    live = _process.live_process(engine.pid, engine.started_at)
    if live is None:
        return None
    repo = resolve_directory(repo)
    return next((launch for launch in _handoffs(home) if _bound_to(launch, live) and same_path(launch.repo, repo)), None)


def claim_handoff(home: Path, repo: Path, engine: _process.ProcessInfo, code: str) -> GuardianLaunch | None:
    if not LAUNCH_ID_PATTERN.fullmatch(code) or is_member(os.environ):
        return None
    digest = sha256(code.encode("ascii")).hexdigest()
    with contextlib.suppress(OSError, ValueError), FileLock(guardians_lock(home), timeout=CHECK_SECONDS):
        live = _process.live_process(engine.pid, engine.started_at)
        if live is None:
            return None
        repo = resolve_directory(repo)
        launches = list(_handoffs(home))
        if any(_bound_to(launch, live) for launch in launches):
            return None
        for launch in launches:
            state = launch.handoff
            if state is None or "claimDigest" not in state or not same_path(launch.repo, repo):
                continue
            if compare_digest(str(state["claimDigest"]), digest) and datetime.now(UTC) < datetime.fromisoformat(str(state["expiresAt"])) and not stop_raised(home):
                bound = {key: state[key] for key in ("launcherPid", "launcherStartedAt")}
                bound.update(enginePid=live.pid, engineStartedAt=live.started_at.isoformat())
                publish_handoff(home, launch, bound)
                return replace(launch, handoff=bound)
    return None


def has_registered_ancestor(home: Path) -> bool:
    if not owner_path_safe(run_folder(home), home):
        return False
    ancestors = {process.pid for process in _process.ancestors(os.getpid())}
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
def stop_all(home: Path, timeout: float = WAIT_SECONDS, poll: float = 0.2, *, updating: bool = False, runners: tuple[psutil.Process, ...] = ()) -> list[int]:
    caller = os.getpid()
    ancestors = {process.pid for process in _process.ancestors(caller)}
    protected = {caller, *ancestors}
    registered_processes = _registered_processes(home)
    alive = _stop_targets([*registered_processes, *runners], protected)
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
