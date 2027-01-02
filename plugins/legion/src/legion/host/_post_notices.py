import logging
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from threading import Thread

from legion.core._home import same_path
from legion.core._launch_record import GuardianLaunch, session_launches
from legion.services.post.letters import Mailbox, Reader
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore


LETTER_POINTER = "A letter arrived. Read it with inbox and take it before working."


Wake = Callable[[GuardianLaunch, str, Path, Callable[[str], None]], bool]


class PostNotices:
    def __init__(self, sessions: SessionStore, wake: Wake, is_open: Callable[[GuardianLaunch], bool]) -> None:
        self.sessions = sessions
        self.wake = wake
        self.is_open = is_open

    def answer(self, destination: Mailbox, session: str) -> bool:
        try:
            return self.start(destination, "", session, only_session=True)
        except (OSError, ValueError):
            logging.getLogger("legion.host").warning("Letter saved; wake failed.")
            return False

    def planned(self, destination: Mailbox, writer: Reader) -> bool:
        try:
            return self.start(destination, "", writer.session, preferred_conversation=writer.conversation)
        except (OSError, ValueError, RuntimeError):
            logging.getLogger("legion.host").warning("Letter saved; wake failed.")
            return False

    def start(self, destination: Mailbox, sender: str, reply_session: str | None, *, only_session: bool = False, preferred_conversation: str | None = None) -> bool:
        targets: dict[str, list[GuardianLaunch]] = {}
        for launch in session_launches(self.sessions.home):
            if launch.session_id == sender or not launch.conversation_id or (only_session and launch.session_id != reply_session):
                continue
            with suppress(OSError, ValueError):
                if not self.is_open(launch):
                    continue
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
        if preferred and preferred_conversation is not None:
            preferred = [launch for launch in preferred if launch.conversation_id == preferred_conversation]
        batches = [preferred] if preferred else list(eligible_sessions.values())
        for launches in batches:
            Thread(target=self.tell, args=(launches,), daemon=True).start()
        return True

    def tell(self, launches: list[GuardianLaunch]) -> None:
        logger = logging.getLogger("legion.host")
        for launch in launches:
            try:
                if self.wake(launch, LETTER_POINTER, self.sessions.home, logger.warning):
                    return
            except (OSError, ValueError):
                logger.warning("Letter saved; wake failed.")
