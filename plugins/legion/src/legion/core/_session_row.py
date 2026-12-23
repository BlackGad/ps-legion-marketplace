from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from legion.core._launch_record import read_registered_guardian_launch
from legion.core._session_store import list_sessions
from legion.core._stop_event import awake_launches


class SessionRow(BaseModel):
    id: str
    guardian: str
    title: str | None
    account: str
    folder: Path
    last_used: datetime
    running: bool


def running_session_ids(home: Path) -> dict[str, set[str]]:
    sessions: dict[str, set[str]] = {}
    for guardian, key, launch_id in awake_launches(home):
        receipt = read_registered_guardian_launch(home, launch_id, guardian, key)
        if receipt is not None and receipt.session_id:
            sessions.setdefault(guardian, set()).add(receipt.session_id)
    return sessions


def session_rows(home: Path, warn: Callable[[str], None]) -> list[SessionRow]:
    running = running_session_ids(home)
    return [
        SessionRow(
            id=session.id,
            guardian=session.guardian,
            title=session.title,
            account=session.account,
            folder=session.folder,
            last_used=session.last_used,
            running=session.id in running.get(session.guardian, set()),
        )
        for session in list_sessions(home, warn)
    ]
