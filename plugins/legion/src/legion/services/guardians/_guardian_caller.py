from collections.abc import Iterable, Mapping
from hmac import compare_digest

from legion.core._launch_record import (
    LAUNCH_ID,
    MEMBER,
    REATTACH,
    REFUSAL,
    GuardianLaunch,
    is_member,
    read_guardian_launch,
    session_launches,
)
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._session import CALL_ID_PATTERN
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.sessions._session_store import SessionStore


class GuardianCaller:
    def __init__(self, sessions: SessionStore, environment: Mapping[str, str]) -> None:
        self.sessions = sessions
        self.environment = environment

    def find(self, session: str | None = None, *, launch_id: str | None = None) -> GuardianLaunch | None:
        if is_member(self.environment):
            raise ValueError(MEMBER)
        identifier = self.environment.get(LAUNCH_ID, "") if launch_id is None else launch_id
        launch = read_guardian_launch(self.sessions.home, identifier) if identifier else None
        if launch is not None:
            if session and (not CALL_ID_PATTERN.fullmatch(session) or not compare_digest(session, launch.call_id)):
                raise ValueError(REATTACH)
        elif session:
            launch = self._session_call(session)
        if launch is not None:
            self._touch(launch)
        return launch

    def service_call(self, call_id: str, launch_id: str | None = None) -> GuardianLaunch:
        launch = read_guardian_launch(self.sessions.home, launch_id) if launch_id else None
        if launch is not None and CALL_ID_PATTERN.fullmatch(call_id) and compare_digest(call_id, launch.call_id):
            if self.sessions.session_removed(launch.session_id):
                raise SessionRemovedError(launch.session_id)
            return launch
        return self._session_call(call_id, () if launch_id else session_launches(self.sessions.home))

    def _touch(self, launch: GuardianLaunch) -> None:
        if launch.session_id:
            if self.sessions.session_removed(launch.session_id):
                raise SessionRemovedError(launch.session_id)
            self.sessions.touch_conversation(launch.session_id, launch.conversation_id)

    def _session_call(self, session: str, launches: Iterable[GuardianLaunch] = ()) -> GuardianLaunch:
        if not CALL_ID_PATTERN.fullmatch(session):
            raise ValueError(REFUSAL)
        short_id = session[:4].lower()
        if self.sessions.session_removed(short_id):
            raise SessionRemovedError(short_id)
        try:
            record = self.sessions.read(short_id)
        except ValueError:
            raise ValueError(REFUSAL) from None
        for conversation in record.conversations:
            if conversation.open_launch_id:
                launch = open_chat_launch(record, conversation)
                if compare_digest(session, launch.call_id):
                    return launch
        for launch in launches:
            if launch.session_id == short_id and compare_digest(session, launch.call_id):
                return launch
        raise ValueError(REFUSAL)
