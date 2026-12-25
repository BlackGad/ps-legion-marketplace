import logging
from collections.abc import Callable
from contextlib import suppress
from functools import partial
from pathlib import Path
from threading import Thread

from legion.core._home import same_path
from legion.core._launch_record import GuardianLaunch, session_launches, tool_hooks
from legion.core._letter_notice import LETTER_POINTER
from legion.host._letter_lines import LetterLines
from legion.services.post.letters import Mailbox
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore


Wake = Callable[[GuardianLaunch, str, Path, Callable[[str], None]], bool]


class PostNotices:
    def __init__(self, sessions: SessionStore, wake: Wake) -> None:
        self.sessions = sessions
        self.wake = wake
        self.lines = LetterLines()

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
        for launches in batches:
            self.lines.schedule(self.tell, launches)
        return True

    def tell(self, launches: list[GuardianLaunch]) -> None:
        conversations = frozenset(launch.conversation_id for launch in launches)
        if not any(self.lines.deliver(launch.conversation_id, conversations) for launch in launches):
            Thread(target=self.queue, args=(launches,), daemon=True).start()

    def queue(self, launches: list[GuardianLaunch]) -> None:
        pending = False
        for launch in launches:
            with suppress(OSError, ValueError):
                if self.wake(launch, LETTER_POINTER, self.sessions.home, lambda _: None):
                    return
            with suppress(OSError, ValueError, KeyError):
                if tool_hooks(launch.tool).get("letterWake"):
                    pending = True
                    continue
            logging.getLogger("legion.host").warning("Letter saved; wake failed.")
        if pending:
            conversations = frozenset(launch.conversation_id for launch in launches)
            self.lines.schedule(partial(self.lines.remember, launches[0].session_id), conversations)
