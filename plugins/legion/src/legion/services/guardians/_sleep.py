import math
import os
import time
from pathlib import Path

import psutil
from filelock import FileLock

from legion.core import (
    _guardian_state,
    _home,
    _settings_io,
    _stop_event,
)
from legion.core._atomic_write import atomic_write_bytes
from legion.core._guardian_state import Awake, GuardianStateError
from legion.services.dispatch import active_for_launch, dispatch_lock

SLEEP_SECONDS = 30.0


def _timeout() -> float:
    try:
        seconds = float(os.environ.get("LEGION_SLEEP_TIMEOUT", SLEEP_SECONDS))
    except ValueError:
        return SLEEP_SECONDS
    return seconds if math.isfinite(seconds) and seconds > 0 else SLEEP_SECONDS


def _capture(launch: Awake) -> list[psutil.Process]:
    try:
        process = psutil.Process(launch.pid)
        if process.create_time() != launch.started:
            return []
        captured = [process, *process.children(recursive=True)]
        caller = psutil.Process()
        if set(captured).intersection([caller, *caller.parents()]):
            raise GuardianStateError(f"this command runs inside {launch.guardian}'s launch; wait for it to return, then run this again")
        return captured
    except psutil.NoSuchProcess:
        return []
    except psutil.AccessDenied as error:
        raise GuardianStateError(f"cannot inspect {error.pid or launch.pid}; run this again") from None


def _survivor(process: psutil.Process) -> str:
    try:
        name = process.name()
    except psutil.Error:
        name = "process"
    return f"{name} pid {process.pid}"


def sleep(home: Path, guardian: str, *, launch_id: str | None) -> list[str]:
    _home.check_guardian_id(guardian)
    lock = _home.guardians_lock(home)
    skipped = [f"skip: sleep {guardian} (already asleep)"]
    with FileLock(lock):
        _guardian_state.require_no_update(home)
        channels = [channel for channel in _settings_io.load(home).channels if channel.guardian == guardian]
        observed = _guardian_state.observe(home, channels)
        launches = [entry for entry in observed.awake if entry.guardian == guardian]
        if len(launches) > 1:
            ids = ", ".join(entry.launch_id for entry in launches[:2])
            raise GuardianStateError(f"{guardian} has two live launches ({ids}); check legion status")
        if not launches:
            if observed.receivers:
                path, pid = observed.receivers[0]
                raise GuardianStateError(f"{path} names live process {pid}. Close that receiver, or delete the file if none runs.")
            return skipped
        (launch,) = launches
        if launch_id is not None and launch_id != launch.launch_id:
            raise GuardianStateError(f"{guardian} is awake in {launch.repo_key} with launch {launch.launch_id}; check legion status and use that launch id")
        marker = _stop_event.stop_marker(home, launch.launch_id)
        with dispatch_lock(home):
            if active := active_for_launch(home, launch.launch_id):
                ids = ", ".join(active)
                raise GuardianStateError(f"{guardian} has active dispatches ({ids}); wait for them, then run this again")
            captured = _capture(launch)
            if not _home.owner_path_safe(marker, home):
                raise GuardianStateError(_home.link_refusal(marker))
            if not marker.exists():
                atomic_write_bytes(marker, b"", keep_mode=False)

    deadline = time.monotonic() + _timeout()
    while True:
        observed = _guardian_state.observe(home, channels)
        live = next((entry for entry in observed.awake if entry.launch_id == launch.launch_id), None)
        process = next((item for item in captured if _stop_event.still_running(item)), None)
        if live is None and process is None and not observed.receivers:
            with FileLock(lock):
                if not _home.owner_path_safe(marker, home):
                    raise GuardianStateError(_home.link_refusal(marker))
                marker.unlink(missing_ok=True)
            return [f"asleep: {guardian} (launch {launch.launch_id})"] if captured else skipped
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            if process is not None:
                survivor = _survivor(process)
            elif live is not None:
                survivor = f"launcher pid {live.pid}"
            else:
                path, pid = observed.receivers[0]
                survivor = f"{path} pid {pid}"
            raise GuardianStateError(f"{guardian} did not stop: {survivor} still runs; close it and run this again")
        time.sleep(min(0.05, remaining))
