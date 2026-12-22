import hashlib
import json
import os
from pathlib import Path
from uuid import uuid4

from legion.core._home import guardian_profile, repo_key, run_folder
from legion.core._launch_record import launch_path, publish_launch
from legion.services.repository._repository import PROJECT_FILE


def mailbox(home: Path, name: str, guardian: str = "keeper") -> Path:
    repo = home / name
    project = repo / PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    profile = guardian_profile(home, guardian)
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text("Fixture guardian", encoding="utf-8")
    return repo


def launch(home: Path, repo: Path, *, pid: int | None = None, mode: str = "guardian") -> str:
    pid = os.getpid() if pid is None else pid
    identifier = uuid4().hex if mode != "member" else "member"
    folder = run_folder(home)
    folder.mkdir(parents=True, exist_ok=True)
    registration = folder / f"{pid}.pid"
    lines = [str(pid), "claude" if mode == "mismatched" else "codex", "fixture-account", identifier]
    if mode != "generic":
        lines += ["keeper", repo_key(repo)]
    registration.write_text("\n".join(lines), encoding="utf-8")
    if mode == "expired":
        os.utime(registration, (1, 1))
    if mode != "member":
        pairing = ("telegram", "bot") if mode == "pairing" else None
        guardian = "" if mode == "generic" else "keeper"
        publish_launch(launch_path(home, identifier), "codex", "fixture-account", guardian=guardian, repo=repo, channel="", pairing=pairing)
    return identifier


def pack(destination: Path, *, message_id: str = "send-1", **extra: str) -> dict[str, str]:
    return {
        "metadata": json.dumps(
            {
                "destination": {"repository": str(destination), "guardian": "keeper"},
                "message_id": message_id,
                "manifest": {
                    "text": "fixture private letter cid:note",
                    "parts": [
                        {"part_id": "note", "display_name": "note.bin", "size": 3, "digest": hashlib.sha256(b"\x00\xff\n").hexdigest()},
                    ],
                },
                **extra,
            }
        )
    }


PARTS = {"note": b"\x00\xff\n"}
LETTERS = "/post/letters"
LAUNCH_HEADER = "Legion-Launch-Id"
