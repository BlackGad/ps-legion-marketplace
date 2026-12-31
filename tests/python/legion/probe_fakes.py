import time
from collections.abc import Callable
from pathlib import Path
from queue import Empty, SimpleQueue
from types import SimpleNamespace

import pytest
from waiting import eventually

from legion.services import limits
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


def hold_stdio_deadline(monkeypatch: pytest.MonkeyPatch, pid_file: Path | None = None, *, before_hang: int = 0) -> float:
    now = 0.0

    class Replies(SimpleQueue[bytes | None]):
        def get(self, block: bool = True, timeout: float | None = None) -> bytes | None:
            nonlocal before_hang, now
            assert timeout is not None
            assert 0 < timeout <= 3
            if before_hang:
                before_hang -= 1
                read = super().get
                return wait_for_reply(lambda: read(block=False))
            assert pid_file is not None
            eventually(pid_file.is_file, "fake probe grandchild to publish its PID")
            now += timeout
            raise Empty

    # The caller and the probe share a clock. The harness waits on real time.
    clock = SimpleNamespace(monotonic=lambda: now, time=time.time)
    monkeypatch.setattr(limits, "time", clock)
    monkeypatch.setattr(_stdio, "time", clock)
    monkeypatch.setattr(_stdio, "SimpleQueue", Replies)
    return 3
