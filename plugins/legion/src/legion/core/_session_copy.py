from pathlib import Path

from legion.core._session import CALL_ID_PATTERN, Session
from legion.core._session_handoff import read_handoff
from legion.core._session_store import create_session, read_session


def copy_session(home: Path, session_id: str, tool: str, account: str) -> Session:
    source = read_session(home, session_id)
    if source.account == account:
        raise ValueError("Choose another account.")
    handoff = read_handoff(home, session_id)
    if handoff.state not in {"missing", "empty", "ok"}:
        raise ValueError(handoff.message)
    if handoff.text and CALL_ID_PATTERN.search(handoff.text):
        raise ValueError("The source handoff contains a call ID. Remove it before copying.")
    # Include a rename that landed while the handoff was being read.
    source = read_session(home, session_id)
    return create_session(home, source.guardian, tool, account, source.folder, source=source, handoff=handoff.text)
