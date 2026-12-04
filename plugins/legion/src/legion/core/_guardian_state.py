from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import psutil
from filelock import FileLock, Timeout

from legion.core import _home, _process, _stop_event
from legion.core._settings_models import Channel, ChannelDescriptor
from legion.core._validate import load_descriptors

UPDATE_RUNNING = "an update is running; try again after it"


class GuardianStateError(Exception):
    pass


@dataclass(frozen=True)
class Awake:
    guardian: str
    repo_key: str
    launch_id: str
    pid: int
    started: float


@dataclass(frozen=True)
class Observation:
    awake: list[Awake]
    receivers: list[tuple[Path, int]]


def _receiver_pid(path: Path, home: Path) -> int | None:
    if not _home.owner_path_safe(path, home):
        raise GuardianStateError(_home.link_refusal(path))
    try:
        pid = int(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return None
    except OSError:
        raise GuardianStateError(f"{path} cannot be read now; run this again") from None
    if pid > 0:
        try:
            if _stop_event.still_running(psutil.Process(pid)):
                return pid
        except psutil.NoSuchProcess:
            pass
        except psutil.AccessDenied:
            return pid
    return None


def observe(home: Path, channels: Iterable[Channel]) -> Observation:
    try:
        awake = [Awake(lines[4], lines[5], lines[3], process.pid, process.create_time()) for process, lines in _stop_event.registrations(home)]
    except OSError as error:
        raise GuardianStateError(str(error)) from None

    descriptors = {descriptor.id: descriptor for descriptor in load_descriptors(ChannelDescriptor, "channel.json")}
    paths: dict[Path, None] = {}
    for channel in channels:
        descriptor = descriptors.get(channel.kind)
        if descriptor is None:
            raise GuardianStateError(f"unknown channel kind '{channel.kind}'")
        for state in (descriptor.state or {}).values():
            folder = _home.channel_folder(state.folder, channel.id, home)
            for filename in (descriptor.receiver_pid_files or {}).values():
                paths[folder / filename] = None
    return Observation(awake, [(path, pid) for path in paths if (pid := _receiver_pid(path, home)) is not None])


def require_no_update(home: Path) -> None:
    if _stop_event.stop_raised(home):
        raise GuardianStateError(UPDATE_RUNNING)
    lock = _home.run_folder(home) / "self-update.lock"
    if not _home.owner_path_safe(lock, home):
        raise GuardianStateError(_home.link_refusal(lock))
    try:
        lock.stat()
        with FileLock(lock, timeout=0, preserve_lock_file=True):
            pass
    except FileNotFoundError:
        return
    except Timeout:
        raise GuardianStateError(UPDATE_RUNNING) from None
    except OSError:
        raise GuardianStateError(f"{lock} cannot be read now; run this again") from None


def _launch_receiver(path: Path, pid: int, launch: Awake, launchers: set[int]) -> bool:
    if pid in launchers:
        return False
    process = _process.process_info(pid)
    if process is None:
        return False
    try:
        written = datetime.fromtimestamp(path.stat().st_mtime, UTC)
        if not (process.started_at <= written or _process.same_start_time(process.started_at, written)) or int(path.read_text(encoding="utf-8")) != pid:
            return False
    except (OSError, ValueError):
        return False
    started = datetime.fromtimestamp(launch.started, UTC)
    owner = next((parent for parent in _process.ancestors(pid) if parent.pid in launchers), None)
    return owner is not None and owner.pid == launch.pid and _process.same_start_time(owner.started_at, started)


def require_clear(home: Path, *, guardians: Iterable[str], repos: Iterable[Path], channels: Iterable[Channel], allow_launch: str = "") -> None:
    participants = set(guardians)
    endpoints = [_home.resolve_directory(repo) for repo in repos]
    observed = observe(home, channels)
    allowed = [entry for entry in observed.awake if allow_launch and entry.launch_id == allow_launch]
    launch = allowed[0] if len(allowed) == 1 else None
    for entry in observed.awake:
        if entry == launch:
            continue
        if entry.guardian in participants or any(_home.same_path(_home.resolve_directory(Path(entry.repo_key)), repo) for repo in endpoints):
            launches = [item.launch_id for item in observed.awake if item.guardian == entry.guardian]
            if len(launches) > 1:
                raise GuardianStateError(f"{entry.guardian} has two live launches ({', '.join(launches[:2])}); check legion status")
            raise GuardianStateError(f"{entry.guardian} is awake in {entry.repo_key}; close it first")
    launchers = {entry.pid for entry in observed.awake}
    for path, pid in observed.receivers:
        if launch is not None and _launch_receiver(path, pid, launch, launchers):
            continue
        raise GuardianStateError(f"{path} names live process {pid}. Close that receiver, or delete the file if none runs.")
