from collections.abc import Mapping
from hmac import compare_digest
from pathlib import Path

from legion.core._launch_record import (
    LAUNCH_ID,
    MEMBER,
    REATTACH,
    REFUSAL,
    GuardianLaunch,
    is_member,
    read_guardian_launch,
)
from legion.services.sessions._launch_session import open_chat_launch
from legion.services.sessions._session import CALL_ID_PATTERN
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.sessions._session_store import SessionStore


class GuardianCaller:
    def __init__(self, home: Path, environment: Mapping[str, str], *, session_store: SessionStore) -> None:
        self.session_store = session_store
        self.home = home
        self.environment = environment

    def find(self, session: str | None = None, *, launch_id: str | None = None) -> GuardianLaunch | None:
        if is_member(self.environment):
            raise ValueError(MEMBER)
        identifier = self.environment.get(LAUNCH_ID, "") if launch_id is None else launch_id
        launch = read_guardian_launch(self.home, identifier) if identifier else None
        if launch is not None:
            if session and (not CALL_ID_PATTERN.fullmatch(session) or not compare_digest(session, launch.call_id)):
                raise ValueError(REATTACH)
        elif session:
            launch = self._open_chat(session)
        if launch and launch.session_id:
            if self.session_store.session_removed(launch.session_id):
                raise SessionRemovedError(launch.session_id)
            self.session_store.touch_session(launch.session_id)
        return launch

    def _open_chat(self, session: str) -> GuardianLaunch:
        if not CALL_ID_PATTERN.fullmatch(session):
            raise ValueError(REFUSAL)
        short_id = session[:4].lower()
        if self.session_store.session_removed(short_id):
            raise SessionRemovedError(short_id)
        try:
            record = self.session_store.read_session(short_id)
        except ValueError:
            raise ValueError(REFUSAL) from None
        if not record.open_launch_id:
            raise ValueError(REFUSAL)
        launch = open_chat_launch(record)
        if not compare_digest(session, launch.call_id):
            raise ValueError(REFUSAL)
        return launch
