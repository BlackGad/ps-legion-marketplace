from collections.abc import Iterable
from contextlib import suppress

from legion.core._home import resolve_directory
from legion.core._launch_record import (
    GuardianLaunch,
    read_guardian_launch,
)
from legion.services.sessions._conversation import Conversation
from legion.services.sessions._session import Session, activity_text
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.sessions._session_store import SessionStore


def open_chat_launch(session: Session, conversation: Conversation) -> GuardianLaunch:
    return GuardianLaunch(
        tool=conversation.tool,
        account=conversation.account,
        launch_id=conversation.open_launch_id,
        guardian=session.guardian,
        repo=resolve_directory(conversation.folder),
        channel="",
        session_id=session.id,
        open_chat=True,
        conversation_id=conversation.id,
    )


def current_guardian_launch(sessions: SessionStore, launch: GuardianLaunch) -> GuardianLaunch | None:
    # Recheck a known receipt at a write boundary without identifying the caller again.
    if launch.open_chat:
        if sessions.session_removed(launch.session_id):
            raise SessionRemovedError(launch.session_id)
        try:
            record = sessions.read(launch.session_id)
        except (OSError, ValueError):
            return None
        conversation = next((item for item in record.conversations if item.id == launch.conversation_id and item.open_launch_id == launch.launch_id), None)
        return open_chat_launch(record, conversation) if conversation is not None else None
    current = read_guardian_launch(sessions.home, launch.launch_id)
    if current and current.session_id and sessions.session_removed(current.session_id):
        raise SessionRemovedError(current.session_id)
    return current


def session_activity_labels(launches: Iterable[GuardianLaunch], *, sessions: SessionStore) -> list[str]:
    labels = []
    for identifier in sorted({launch.session_id for launch in launches}):
        with suppress(ValueError):
            at = sessions.read(identifier).last_activity
            labels.append(f"session {identifier} ({activity_text(at)})")
    return labels
