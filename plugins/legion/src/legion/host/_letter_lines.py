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
    kept: bool = False


class LetterLines:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._waiting: dict[str, LetterLine] = {}
        self._pending: set[str] = set()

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

    def deliver(self, conversation: str) -> bool:
        line = self._waiting.get(conversation)
        if line is None or line.result is not None:
            return False
        line.result = LetterEvent.WAKE
        line.changed.set()
        return True

    def remember(self, session: str) -> None:
        if self._loop is None:
            return
        for line in self._waiting.values():
            if line.launch.session_id == session and line.result is None and not line.kept:
                line.kept = True
                line.changed.set()
                return
        self._pending.add(session)

    async def stream(self, launch: GuardianLaunch, has_waiting: Callable[[], Awaitable[bool]]) -> AsyncGenerator[str]:
        if self._loop is None:
            return
        conversation, session = launch.conversation_id, launch.session_id
        if (old := self._waiting.pop(conversation, None)) and old.result is None:
            old.result = LetterEvent.CLOSE
            old.changed.set()
        line = LetterLine(launch, kept=session in self._pending)
        self._waiting[conversation] = line
        self._pending.discard(session)
        try:
            yield f"{LetterEvent.READY}\n"
            while self._loop is not None and line.result is None:
                if line.kept:
                    waiting = await has_waiting()
                    if line.result is None and waiting:
                        line.result = LetterEvent.WAKE
                    line.kept = waiting
                    continue
                if session in self._pending:
                    self._pending.remove(session)
                    line.kept = True
                    continue
                line.changed.clear()
                await line.changed.wait()
            result = line.result if self._loop is not None else None
            if result is None:
                return
            yield f"{result}\n"
            if result == LetterEvent.WAKE:
                line.kept = False
        finally:
            if self._waiting.get(conversation) is line:
                del self._waiting[conversation]
            # Keep the notice if the line closed before its wake was sent.
            if line.kept:
                self.remember(session)
