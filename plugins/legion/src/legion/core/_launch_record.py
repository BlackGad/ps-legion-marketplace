# The launcher's receipt for the client it spawned.

import os
import re
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import run_folder
from legion.core._lease_record import Lease
from legion.core._run import is_member

LAUNCH_ID = "LEGION_LAUNCH_ID"


def launch_path(home: Path, launch_id: str) -> Path:
    return run_folder(home) / f"{launch_id}.launch"


def requesting_launch_id() -> str:
    if is_member(os.environ):
        return ""
    return os.environ.get(LAUNCH_ID, "")


def publish_launch(launch: Path, tool: str, account: str) -> None:
    receipt = Lease(tool, account, launch.stem)
    atomic_write_bytes(launch, receipt.to_json().encode(), keep_mode=False)


def read_launch(home: Path, launch_id: str) -> Lease | None:
    if not re.fullmatch(r"[0-9a-f]{32}", launch_id):
        return None
    try:
        launch = Lease.from_json(launch_path(home, launch_id).read_text(encoding="utf-8"))
        return launch if launch.launch_id == launch_id else None
    except (OSError, ValueError, TypeError):
        return None
