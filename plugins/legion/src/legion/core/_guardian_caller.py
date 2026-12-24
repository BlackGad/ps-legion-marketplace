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
from legion.core._session import CALL_ID_PATTERN
from legion.core._session_removed import SessionRemovedError
from legion.core._session_store import read_session, session_removed, touch_session


class GuardianCaller:
    def __init__(self, home: Path, environment: Mapping[str, str]) -> None:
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
            if session_removed(self.home, launch.session_id):
                raise SessionRemovedError(launch.session_id)
            touch_session(self.home, launch.session_id)
        return launch

    def require(self, session: str | None = None, place: Path | None = None, *, launch_id: str | None = None) -> GuardianLaunch:
        launch = self.find(session, launch_id=launch_id)
        if launch is None:
            raise ValueError(missing_guardian(place))
        return launch

    def _open_chat(self, session: str) -> GuardianLaunch:
        if not CALL_ID_PATTERN.fullmatch(session):
            raise ValueError(REFUSAL)
        short_id = session[:4].lower()
        if session_removed(self.home, short_id):
            raise SessionRemovedError(short_id)
        try:
            record = read_session(self.home, short_id)
        except ValueError:
            raise ValueError(REFUSAL) from None
        if not record.open_launch_id:
            raise ValueError(REFUSAL)
        launch = GuardianLaunch.from_open_chat(record)
        if not compare_digest(session, launch.call_id):
            raise ValueError(REFUSAL)
        return launch


def missing_guardian(place: Path | None = None) -> str:
    message = f"no Guardian launch for {place}" if place is not None else "no Guardian launch"
    return f"{message}. Pass your call ID as `session`. If you lost it, call `overseer` with your short session ID to continue from a copy of the handoff."
