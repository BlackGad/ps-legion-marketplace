# The launcher's receipt for the client it spawned.

import os
import re
import time
from pathlib import Path

from legion.core._home import run_folder
from legion.core._lease_record import Lease

LAUNCH_ID = "LEGION_LAUNCH_ID"


def launch_path(home: Path, launch_id: str) -> Path:
    return run_folder(home) / f"{launch_id}.launch"


def requesting_launch_id() -> str:
    if os.environ.get("LEGION_ROLE", "").lower() == "member" or os.environ.get("LEGION_TASK"):
        return ""
    return os.environ.get(LAUNCH_ID, "")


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
