# The launcher's receipt for the client it spawned.

import os
import re
import socket
import time
from datetime import UTC, datetime
from pathlib import Path

from psutil import Process

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import run_folder
from legion.core._lease_record import Lease, round_trip
from legion.core._run import is_member

LAUNCH_ID = "LEGION_LAUNCH_ID"


def launch_path(home: Path, launch_id: str) -> Path:
    return run_folder(home) / f"{launch_id}.launch"


def requesting_launch_id() -> str:
    if is_member(os.environ):
        return ""
    return os.environ.get(LAUNCH_ID, "")


def publish_launch(launch: Path, identity: Process, tool: str, account: str, started: datetime, *, shim: bool) -> None:
    receipt = Lease(
        tool=tool,
        account=account,
        pid=identity.pid,
        process_started_at=datetime.fromtimestamp(identity.create_time(), UTC),
        host=socket.gethostname(),
        started_at=round_trip(started) + "+00:00",
        launch_id=launch.stem,
        shim=shim,
    )
    atomic_write_bytes(launch, receipt.to_json().encode(), keep_mode=False)


def read_launch(home: Path, launch_id: str) -> Lease | None:
    if not re.fullmatch(r"[0-9a-f]{32}", launch_id):
        return None
    path = launch_path(home, launch_id)
    deadline = time.monotonic() + 3
    while True:
        try:
            launch = Lease.from_json(path.read_text(encoding="utf-8"))
            return launch if launch.launch_id == launch_id else None
        except FileNotFoundError:
            if time.monotonic() >= deadline or not path.with_suffix(".pending").is_file():
                return None
            time.sleep(0.025)
        except (OSError, ValueError, TypeError):
            return None
