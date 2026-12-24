import hashlib
import json
from pathlib import Path
from uuid import uuid4

from legion.core._launch_record import (
    GuardianLaunch,
    launch_path,
    Pairing,
)
from legion.core._launch_writer import publish_launch
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.repository._repository import PROJECT_FILE


def mailbox(home: Path, name: str, guardian: str = "keeper") -> Path:
    repo = home / name
    project = repo / PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    profile = GuardianStore(home).guardian_profile(guardian)
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text("Fixture guardian", encoding="utf-8")
    return repo


def launch(home: Path, repo: Path, *, mode: str = "guardian") -> str:
    identifier = uuid4().hex if mode != "member" else "member"
    if mode != "member":
        pairing = Pairing("telegram", "bot") if mode == "pairing" else None
        guardian = "" if mode == "generic" else "keeper"
        publish_launch(launch_path(home, identifier), GuardianLaunch("codex", "fixture-account", identifier, guardian=guardian, repo=repo, channel="", pairing=pairing))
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
