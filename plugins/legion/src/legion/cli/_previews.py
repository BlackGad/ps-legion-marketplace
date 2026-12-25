from collections.abc import Callable, Mapping
from concurrent.futures import Future
from threading import Thread

from legion.console import Cell


class Previews:
    # The values beside menu entries, read in the background.

    def __init__(self, readers: Mapping[str, Callable[[], Cell]]) -> None:
        self.readers = readers
        self.values: dict[str, Cell] = {}
        self.pending: dict[str, Future[None]] = {}

    def refresh(self, invalidate: Callable[[], None]) -> None:
        for name, load in self.readers.items():
            existing = self.pending.get(name)
            if existing is None or existing.done():
                existing = self.pending[name] = Future()
                Thread(target=self._read, args=(name, load, existing), daemon=True).start()
            existing.add_done_callback(lambda _done: invalidate())

    def _read(self, name: str, load: Callable[[], Cell], done: Future[None]) -> None:
        try:
            self.values[name] = load()
        except Exception:
            # A preview is optional. Keep the last value if refreshing it fails.
            pass
        finally:
            done.set_result(None)
