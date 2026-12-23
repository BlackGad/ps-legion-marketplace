from collections.abc import Callable
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel

from legion.core._guardian_store import read_guardian
from legion.core._home import guardian_profile
from legion.core._launch_record import read_registered_guardian_launch
from legion.core._session_store import list_sessions
from legion.core._stop_event import awake_launches


class SessionRow(BaseModel):
    id: str
    guardian: str
    guardian_name: str
    title: str | None
    account: str
    folder: Path
    last_used: datetime
    running: bool


def running_session_ids(home: Path) -> dict[str, set[str]]:
    sessions: dict[str, set[str]] = {}
    for launch in awake_launches(home):
        receipt = read_registered_guardian_launch(home, launch.launch_id, launch.guardian, launch.repository)
        if receipt is not None and receipt.session_id:
            sessions.setdefault(launch.guardian, set()).add(receipt.session_id)
    return sessions


def session_rows(home: Path, warn: Callable[[str], None]) -> list[SessionRow]:
    sessions = list_sessions(home, warn)
    running = running_session_ids(home)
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
            folder=session.folder,
            last_used=session.last_used,
            running=session.id in running.get(session.guardian, set()),
        )
        for session in sorted(sessions, key=lambda session: not session.pinned)
    ]
