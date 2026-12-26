from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from legion.core._launch_record import GuardianLaunch, session_launches
from legion.core._stop_event import registered_launcher
from legion.services.sessions._conversation import Conversation
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._session import RECENT, Session
from legion.services.sessions._session_store import SessionStore


@dataclass(frozen=True)
class OpenConversation:
    session: Session
    conversation: Conversation
    launch: GuardianLaunch


# A conversation is open while its launcher runs. An open chat has no launcher, so its recent activity counts.
# `warn` gets each damaged record with the Guardian it belongs to, when that is known.
def open_conversations(store: SessionStore, now: datetime, warn: Callable[[str, str | None], None]) -> list[OpenConversation]:
    launches = {launch.conversation_id: launch for launch in session_launches(store.home) if registered_launcher(store.home, launch) is not None}
    warnings: list[str] = []
    sessions = store.list_sessions(warnings.append)
    for warning in warnings:
        warn(warning, next((session.guardian for session in sessions if warning.startswith(f"session {session.id} ")), None))
    found = []
    for session in sessions:
        for conversation in session.conversations:
            launch = launches.get(conversation.id)
            if launch is None and conversation.open_launch_id and now - conversation.last_activity < RECENT:
                launch = open_chat_launch(session, conversation)
            if launch is not None:
                found.append(OpenConversation(session, conversation, launch))
    return found
