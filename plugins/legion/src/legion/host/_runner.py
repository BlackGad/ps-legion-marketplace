from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Protocol

from legion.host._service_state import ServiceState

type Ready = Callable[[ServiceState], Callable[[], bool] | None]


class Runner(Protocol):
    def handle_interrupts(self) -> AbstractContextManager[None]: ...

    def serve(self, make_state: Callable[[int], ServiceState], ready: Ready, preferred_port: int | None, /) -> None: ...
