import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field

from legion.core._launch_record import GuardianLaunch
from legion.core._letter_notice import LetterEvent


@dataclass
class LetterLine:
    launch: GuardianLaunch
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    result: LetterEvent | None = None
    kept: frozenset[str] = frozenset()


class LetterLines:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._waiting: dict[str, LetterLine] = {}
        self._pending: dict[str, frozenset[str]] = {}

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()

    def stop(self) -> None:
        self._loop = None
        for line in self._waiting.values():
            line.changed.set()
        self._waiting.clear()
        self._pending.clear()

    def schedule[T](self, action: Callable[[T], None], value: T) -> None:
        loop = self._loop
        if loop is not None:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(action, value)

    def open_launches(self) -> set[str]:
        return {line.launch.launch_id for line in self._waiting.values()}

    def close_launches(self, launches: set[str]) -> None:
        for line in self._waiting.values():
            if line.launch.launch_id in launches:
                line.result = LetterEvent.CLOSE
                line.changed.set()

    def deliver(self, conversation: str, conversations: frozenset[str]) -> bool:
        line = self._waiting.get(conversation)
        if line is None or line.result is not None:
            return False
        line.result = LetterEvent.WAKE
        line.kept |= conversations
        line.changed.set()
        return True

    def remember(self, session: str, conversations: frozenset[str]) -> None:
        if self._loop is None:
            return
        for conversation, line in self._waiting.items():
            if conversation in conversations and line.launch.session_id == session and line.result is None and not line.kept:
                line.kept = conversations
                line.changed.set()
                return
        self._pending[session] = self._pending.get(session, frozenset()) | conversations

    def _take_pending(self, session: str, conversation: str) -> frozenset[str]:
        if conversation in self._pending.get(session, frozenset()):
            return self._pending.pop(session)
        return frozenset()

    async def stream(self, launch: GuardianLaunch, has_waiting: Callable[[], Awaitable[bool]]) -> AsyncGenerator[str]:
        if self._loop is None:
            return
        conversation, session = launch.conversation_id, launch.session_id
        if (old := self._waiting.pop(conversation, None)) and old.result is None:
            old.result = LetterEvent.CLOSE
            old.changed.set()
        line = LetterLine(launch, kept=self._take_pending(session, conversation))
        self._waiting[conversation] = line
        try:
            yield f"{LetterEvent.READY}\n"
            while self._loop is not None and line.result is None:
                if line.kept:
                    waiting = await has_waiting()
                    if line.result is None and waiting:
                        line.result = LetterEvent.WAKE
                    if not waiting and line.result != LetterEvent.WAKE:
                        line.kept = frozenset()
                    continue
                line.kept = self._take_pending(session, conversation)
                if line.kept:
                    continue
                line.changed.clear()
                await line.changed.wait()
            result = line.result if self._loop is not None else None
            if result is None:
                return
            yield f"{result}\n"
            if result == LetterEvent.WAKE:
                line.kept = frozenset()
        finally:
            if self._waiting.get(conversation) is line:
                del self._waiting[conversation]
            # Keep the notice if the line closed before its wake was sent.
            if line.kept:
                self.remember(session, line.kept)
