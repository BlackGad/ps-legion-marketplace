"""Launch receipts for tests that exercise a shell independently of its client."""

import json
import os
import socket
from pathlib import Path
from uuid import uuid4

from legion.core._home import run_folder
from legion.core._process import process_started_at
from legion.core._lease_record import Lease, lease_path, round_trip


def register_launch(home: Path, tool: str = "claude", account: str = "owner", *, pid: int | None = None, shim: bool = False) -> str:
    pid = pid or os.getpid()
    started = process_started_at(pid)
    assert started is not None
    launch_id = uuid4().hex
    receipt = Lease(tool, account, pid, started, socket.gethostname(), "2026-11-18T10:00:00.0000000+00:00", launch_id=launch_id, shim=shim)
    folder = run_folder(home)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{launch_id}.launch").write_text(receipt.to_json(), encoding="utf-8")
    return launch_id


def own_started_at() -> str:
    started = process_started_at(os.getpid())
    assert started is not None
    return round_trip(started) + "Z"


def write_lease(repo: Path, **fields: object) -> Path:
    data: dict[str, object] = {
        "tool": "codex",
        "account": "owner",
        "pid": os.getpid(),
        "processStartedAt": own_started_at(),
        "host": socket.gethostname(),
        "startedAt": "2026-11-18T10:00:00Z",
    }
    data.update(fields)
    path = lease_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({key: value for key, value in data.items() if value is not None}), encoding="utf-8")
    return path
