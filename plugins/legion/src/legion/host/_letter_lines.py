import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import suppress

from legion.core._letter_notice import LetterEvent


# One waiting line per conversation, with a pending notice when there is no line.
class LetterLines:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._waiting: dict[str, asyncio.Future[LetterEvent | None]] = {}
        self._pending: set[str] = set()

    def start(self) -> None:
        self._loop = asyncio.get_running_loop()

    def stop(self) -> None:
        self._loop = None
        for line in self._waiting.values():
            if not line.done():
                line.set_result(None)
        self._waiting.clear()
        self._pending.clear()

    def schedule[T](self, action: Callable[[T], None], value: T) -> None:
        loop = self._loop
        if loop is not None:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(action, value)

    def deliver(self, conversation: str) -> bool:
        line = self._waiting.pop(conversation, None)
        if line is None or line.done():
            return False
        line.set_result(LetterEvent.WAKE)
        return True

    def remember(self, conversation: str) -> None:
        if self._loop is not None and not self.deliver(conversation):
            self._pending.add(conversation)

    async def stream(self, conversation: str) -> AsyncIterator[str]:
        if self._loop is None:
            return
        old = self._waiting.get(conversation)
        if old is not None and not old.done():
            old.set_result(LetterEvent.CLOSE)
        line: asyncio.Future[LetterEvent | None] = asyncio.get_running_loop().create_future()
        self._waiting[conversation] = line
        try:
            if conversation in self._pending:
                self._pending.remove(conversation)
                self.deliver(conversation)
            yield f"{LetterEvent.READY}\n"
            if result := await line:
                yield f"{result}\n"
        finally:
            if self._waiting.get(conversation) is line:
                del self._waiting[conversation]
