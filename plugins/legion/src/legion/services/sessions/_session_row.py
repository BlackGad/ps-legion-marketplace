from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from legion.services.sessions._conversation import Conversation

from pydantic import BaseModel, Field, field_serializer

from legion.services.stores import Stores


class SessionRow(BaseModel):
    id: str
    guardian: str
    guardian_name: str
    title: str | None
    account: str
    tool: str = Field(default="", exclude=True)
    folder: Path | None
    last_activity: datetime
    pinned: bool = Field(default=False, exclude=True)
    conversations: list[Conversation]

    @field_serializer("conversations")
    def public_conversations(self, conversations: list[Conversation]) -> list[dict[str, str | datetime | Path]]:
        return [{"id": item.id, "account": item.account, "tool": item.tool, "folder": item.folder, "created": item.created, "last_activity": item.last_activity} for item in conversations]


def session_rows(warn: Callable[[str], None], *, stores: Stores) -> list[SessionRow]:
    sessions = stores.sessions.list_sessions(warn)
    for problem in [problem for session in sessions for problem in session.problems]:
        warn(problem)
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
            account=session.latest.account if session.latest else "",
            tool=session.latest.tool if session.latest else "",
            folder=session.latest.folder if session.latest else None,
            last_activity=session.last_activity,
            pinned=session.pinned,
            conversations=session.conversations,
        )
        for session in sorted(sessions, key=lambda session: not session.pinned)
    ]
