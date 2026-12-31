import time
from collections.abc import Callable
from pathlib import Path
from queue import Empty, SimpleQueue
from types import SimpleNamespace

import pytest
from waiting import eventually

from legion.services.limits.limit_probes import _stdio


def wait_for_reply[T](read: Callable[[], T]) -> T:
    def available() -> tuple[T] | tuple[()]:
        try:
            return (read(),)
        except Empty:
            return ()

    reply = eventually(available, "fake probe to send a reply")
    assert reply
    return reply[0]


def hold_stdio_deadline(monkeypatch: pytest.MonkeyPatch, pid_file: Path, *, before_hang: int = 0, expire: bool = True) -> None:
    now = time.monotonic()

    class Replies(SimpleQueue[bytes | None]):
        def get(self, block: bool = True, timeout: float | None = None) -> bytes | None:
            nonlocal before_hang, now
            if before_hang:
                before_hang -= 1
                read = super().get
                return wait_for_reply(lambda: read(block=False))
            eventually(pid_file.is_file, "fake probe grandchild to publish its PID")
            if expire:
                assert timeout is not None
                assert timeout > 0
                now += timeout
            raise Empty

    # Only the probe sees the controlled clock. The harness waits on real time.
    monkeypatch.setattr(_stdio, "time", SimpleNamespace(monotonic=lambda: now))
    monkeypatch.setattr(_stdio, "SimpleQueue", Replies)
