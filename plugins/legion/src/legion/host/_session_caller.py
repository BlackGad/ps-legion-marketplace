from dataclasses import dataclass

from fastapi import Request

from legion.core._launch_record import GuardianLaunch
from legion.host._post_refusal import VERIFIED_GUARDIAN_REQUIRED
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.post.letters import (
    PostError,
    Reader,
)
from legion.services.sessions._launch_session import current_guardian_launch
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_removed import SessionRemovedError
from legion.services.stores import Stores


@dataclass(eq=False)
class SessionCaller:
    stores: Stores
    caller: GuardianCaller

    def verify(self, request: Request) -> GuardianLaunch:
        values = request.headers.getlist("Legion-Call-Id")
        if len(values) != 1:
            raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")
        try:
            launch = self.caller.service_call(values[0])
            if self._registered(launch):
                return launch
        except SessionRemovedError:
            raise PostError("The Guardian session was removed.", code="forbidden") from None
        except OSError:
            raise PostError("Post could not verify the Guardian session", code="unavailable") from None
        except (ValueError, RecursionError):
            pass
        raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")

    def _registered(self, launch: GuardianLaunch) -> bool:
        if launch.pairing is not None or not launch.session_id or not launch.conversation_id:
            return False
        session = self.stores.sessions.read(launch.session_id)
        return (
            session.guardian == launch.guardian
            and any(item.id == launch.conversation_id and item.tool == launch.tool and item.account == launch.account for item in session.conversations)
            and self.stores.guardians.guardian_profile(launch.guardian).is_file()
        )

    def recheck(self, launch: GuardianLaunch) -> None:
        try:
            current = current_guardian_launch(self.stores.sessions, launch)
            if (
                current is not None
                and current.guardian == launch.guardian
                and current.session_id == launch.session_id
                and current.conversation_id == launch.conversation_id
                and self._registered(current)
            ):
                return
        except SessionRemovedError:
            raise PostError("The Guardian session was removed.", code="forbidden") from None
        except (OSError, ValueError, RecursionError):
            pass
        raise PostError(VERIFIED_GUARDIAN_REQUIRED, code="forbidden")

    def reader(self, launch: GuardianLaunch, *, include_repositories: bool = True) -> Reader:
        try:
            repositories = Reads(self.stores.sessions, launch).repositories() if include_repositories else frozenset()
        except (OSError, ValueError, RecursionError):
            raise PostError("Post could not read the session's repositories", code="unavailable") from None
        return Reader(launch.guardian, launch.session_id, launch.conversation_id, repositories)

    def read_as(self, request: Request) -> Reader:
        return self.reader(self.verify(request))
