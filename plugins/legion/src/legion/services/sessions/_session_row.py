from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from legion.services.stores import Stores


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


def session_rows(warn: Callable[[str], None], *, stores: Stores) -> list[SessionRow]:
    sessions = stores.sessions.list_sessions(warn)
    most_recent: dict[str, str] = {}
    for session in sessions:
        most_recent.setdefault(session.copy_root or session.id, session.id)
    names: dict[str, str] = {}
    for identifier in {session.guardian for session in sessions}:
        names[identifier] = identifier
        with suppress(OSError, ValueError):
            if stores.guardians.guardian_profile(identifier).is_file() and (guardian := stores.guardians.read_guardian(identifier)) is not None:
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
            latest_copy=most_recent[session.copy_root or session.id] == session.id,
        )
        for session in sorted(sessions, key=lambda session: not session.pinned)
    ]


def recent_sessions(rows: list[SessionRow]) -> list[SessionRow]:
    return [row for row in rows if row.pinned or row.latest_copy]
