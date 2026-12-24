from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from legion.core._guardian_store import read_guardian
from legion.core._home import guardian_profile
from legion.core._session import Session
from legion.core._session_store import list_sessions


class SessionRow(BaseModel):
    id: str
    guardian: str
    guardian_name: str
    title: str | None
    account: str
    tool: str = Field(default="", exclude=True)
    folder: Path
    last_activity: datetime
    pinned: bool = Field(default=False, exclude=True)
    latest_copy: bool = Field(default=True, exclude=True)


def session_rows(home: Path, warn: Callable[[str], None]) -> list[SessionRow]:
    sessions = list_sessions(home, warn)
    newest: dict[str, Session] = {}
    for session in sessions:
        root = session.copy_root or session.id
        current = newest.get(root)
        if current is None or (session.created, session.id) > (current.created, current.id):
            newest[root] = session
    names: dict[str, str] = {}
    for identifier in {session.guardian for session in sessions}:
        names[identifier] = identifier
        with suppress(OSError, ValueError):
            if guardian_profile(home, identifier).is_file() and (guardian := read_guardian(home, identifier)) is not None:
                names[identifier] = guardian.name
    return [
        SessionRow(
            id=session.id,
            guardian=session.guardian,
            guardian_name=names[session.guardian],
            title=session.title,
            account=session.account,
            tool=session.tool,
            folder=session.folder,
            last_activity=session.last_activity,
            pinned=session.pinned,
            latest_copy=newest[session.copy_root or session.id].id == session.id,
        )
        for session in sorted(sessions, key=lambda session: not session.pinned)
    ]


def recent_sessions(rows: list[SessionRow]) -> list[SessionRow]:
    return [row for row in rows if row.pinned or row.latest_copy]
