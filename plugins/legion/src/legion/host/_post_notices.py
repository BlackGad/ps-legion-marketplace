import logging
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from threading import Thread

from legion.core._home import same_path
from legion.core._launch_record import GuardianLaunch, session_launches
from legion.services.post import Mailbox
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore


Wake = Callable[[GuardianLaunch, str, Path, Callable[[str], None]], bool]
POINTER = "A letter arrived. Read it with inbox and take it before working."


class PostNotices:
    def __init__(self, sessions: SessionStore, wake: Wake) -> None:
        self.sessions = sessions
        self.wake = wake

    def start(self, destination: Mailbox, sender: str, reply_session: str | None) -> bool:
        targets: dict[str, list[GuardianLaunch]] = {}
        for launch in session_launches(self.sessions.home):
            if launch.session_id == sender or launch.pairing is not None or not launch.conversation_id:
                continue
            with suppress(OSError, ValueError):
                if destination.guardian is not None:
                    if launch.guardian != destination.guardian:
                        continue
                else:
                    repository = destination.repository
                    if repository is None or not any(same_path(repository, path) for path in Reads(self.sessions, launch).repositories()):
                        continue
                targets.setdefault(launch.session_id, []).append(launch)

        eligible_sessions: dict[str, list[GuardianLaunch]] = {}
        for identifier, launches in targets.items():
            try:
                session = self.sessions.read(identifier)
            except (OSError, ValueError):
                continue
            conversations = {item.id: index for index, item in enumerate(session.conversations)}
            eligible = [launch for launch in launches if launch.guardian == session.guardian and launch.conversation_id in conversations]
            if eligible:
                eligible_sessions[identifier] = sorted(eligible, key=lambda launch: conversations[launch.conversation_id])

        if not eligible_sessions:
            return False
        preferred = eligible_sessions.get(reply_session or "")
        batches = [preferred] if preferred else list(eligible_sessions.values())
        Thread(target=self.tell, args=(batches,), daemon=True).start()
        return True

    def tell(self, batches: list[list[GuardianLaunch]]) -> None:
        logger = logging.getLogger("legion.host")
        for launches in batches:
            for launch in launches:
                try:
                    if self.wake(launch, POINTER, self.sessions.home, lambda _: None):
                        break
                except (OSError, ValueError):
                    pass
                logger.warning("Letter saved; wake failed.")
