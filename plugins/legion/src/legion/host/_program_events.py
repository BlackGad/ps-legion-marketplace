import asyncio
from weakref import WeakValueDictionary


class ProgramEvents:
    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None
        self.changed: WeakValueDictionary[str, asyncio.Event] = WeakValueDictionary()
        self.stopping = False

    def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.stopping = False

    def stop(self) -> None:
        self.stopping = True
        for event in list(self.changed.values()):
            event.set()
        self.changed.clear()

    def signal(self, channel: str) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self._pulse, channel)

    def _pulse(self, channel: str) -> None:
        event = self.changed.pop(channel, None)
        if event is not None:
            event.set()

    def change(self, channel: str) -> asyncio.Event:
        return self.changed.setdefault(channel, asyncio.Event())
