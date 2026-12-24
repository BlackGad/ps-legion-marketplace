from collections.abc import Iterable
from contextlib import suppress
from pathlib import Path

from legion.core._home import resolve_directory
from legion.core._launch_record import (
    GuardianLaunch,
    read_guardian_launch,
)
from legion.services.sessions._session import Session, activity_text
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.sessions._session_store import SessionStore


def open_chat_launch(session: Session) -> GuardianLaunch:
    return GuardianLaunch(
        tool=session.tool,
        account=session.account,
        launch_id=session.open_launch_id,
        guardian=session.guardian,
        repo=resolve_directory(session.folder),
        channel="",
        session_id=session.id,
        open_chat=True,
    )


def current_guardian_launch(home: Path, launch: GuardianLaunch, *, session_store: SessionStore) -> GuardianLaunch | None:
    # Recheck a known receipt at a write boundary without identifying the caller again.
    if launch.open_chat:
        if session_store.session_removed(launch.session_id):
            raise SessionRemovedError(launch.session_id)
        try:
            record = session_store.read_session(launch.session_id)
        except ValueError:
            return None
        return open_chat_launch(record) if record.open_launch_id == launch.launch_id else None
    current = read_guardian_launch(home, launch.launch_id)
    if current and current.session_id and session_store.session_removed(current.session_id):
        raise SessionRemovedError(current.session_id)
    return current


def session_activity_labels(launches: Iterable[GuardianLaunch], *, session_store: SessionStore) -> list[str]:
    labels = []
    for identifier in sorted({launch.session_id for launch in launches}):
        with suppress(ValueError):
            at = session_store.read_session(identifier).last_activity
            labels.append(f"session {identifier} ({activity_text(at)})")
    return labels
