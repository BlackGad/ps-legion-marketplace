from pathlib import Path

from legion.services.sessions._session import Session
from legion.services.sessions._session_handoff import HANDOFF_FILE, read_handoff_bytes
from legion.services.sessions._session_store import create_session, read_session


def copy_session(home: Path, session_id: str, tool: str, account: str, *, folder: Path | None = None, open_chat: bool = False) -> Session:
    try:
        handoff = read_handoff_bytes(home, session_id)
    except FileNotFoundError:
        handoff = None
    except (OSError, ValueError):
        raise ValueError(f"Could not read {HANDOFF_FILE} for session {session_id}.") from None
    source = read_session(home, session_id)
    return create_session(home, source.guardian, tool, account, folder or source.folder, source=source, handoff=handoff, open_chat=open_chat)
