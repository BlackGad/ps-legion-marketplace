import hashlib
import json
from pathlib import Path
from uuid import uuid4

from legion.core._launch_record import GuardianLaunch, launch_path, publish_launch
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.repository._repository import PROJECT_FILE
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._session import Session
from legion.services.sessions._session_store import SessionStore


def mailbox(home: Path, name: str, guardian: str = "keeper") -> Path:
    repo = home / name
    project = repo / PROJECT_FILE
    project.parent.mkdir(parents=True)
    project.write_text('{"schemaVersion":1}', encoding="utf-8")
    profile = GuardianStore(home).guardian_profile(guardian)
    profile.parent.mkdir(parents=True, exist_ok=True)
    profile.write_text("Fixture guardian", encoding="utf-8")
    return repo


def caller(home: Path, repo: Path, *, guardian: str = "keeper", session: Session | None = None, open_chat: bool = False) -> GuardianLaunch:
    session = session or SessionStore(home).create_session(guardian, "codex", "fixture-account", repo, open_chat=open_chat)
    conversation = session.conversations[0]
    if open_chat:
        return open_chat_launch(session, conversation)
    identifier = uuid4().hex
    publish_launch(
        launch_path(home, identifier),
        conversation.tool,
        conversation.account,
        guardian=guardian,
        repo=repo,
        channel="",
        session_id=session.id,
        conversation_id=conversation.id,
    )
    return GuardianLaunch(conversation.tool, conversation.account, identifier, guardian, repo, "", session_id=session.id, conversation_id=conversation.id)


def pack(destination: Path, *, guardian: str | None = "keeper", message_id: str = "send-1", **extra: str) -> dict[str, str]:
    return {
        "metadata": json.dumps(
            {
                "destination": {"repository": str(destination), "guardian": guardian},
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
CALL_HEADER = "Legion-Call-Id"
