import logging
import os
import signal
import socket
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from functools import partial
from types import FrameType
from typing import Optional

import uvicorn
from legion.services.post._safe import Safe

from legion.core._service_contract import SHUTDOWN_SECONDS
from legion.host._door import make_app
from legion.host._post_door import PostDoor
from legion.host._program_events import ProgramEvents
from legion.host._runner import Ready
from legion.host._service_state import LOOPBACK, ServiceState
from legion.host._uvicorn_server import Server


class ServerRunner:
    def __init__(self, open_door: Callable[[Callable[[str], None]], AbstractContextManager[PostDoor]], safe: Safe | None = None) -> None:
        self.safe = safe
        self.open_door = open_door
        self.server: Optional[Server] = None
        self.interrupted = False

    @contextmanager
    def handle_interrupts(self) -> Iterator[None]:
        self.interrupted = False
        extra_signal = signal.SIGBREAK if sys.platform == "win32" else signal.SIGHUP
        previous = {sig: signal.signal(sig, self._interrupt) for sig in (signal.SIGINT, signal.SIGTERM, extra_signal)}
        try:
            yield
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)

    def _interrupt(self, _sig: int, _frame: Optional[FrameType]) -> None:
        self._stop()

    def _stop(self) -> None:
        self.interrupted = True
        if self.server is not None:
            self.server.should_exit = True

    def serve(self, make_state: Callable[[int], ServiceState], ready: Ready) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener, ExitStack() as resources:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((LOOPBACK, 0))
            port = int(listener.getsockname()[1])
            state = make_state(port)
            events = ProgramEvents()
            post = resources.enter_context(self.open_door(events.signal))
            app = make_app(state, self._stop, post, events, safe=self.safe)
            config = uvicorn.Config(
                app,
                host=LOOPBACK,
                port=port,
                lifespan="on",
                ws="none",
                proxy_headers=False,
                access_log=False,
                log_config=None,
                log_level=logging.CRITICAL,
                timeout_graceful_shutdown=SHUTDOWN_SECONDS,
                timeout_notify=1,
            )
            self.server = Server(config, partial(ready, state), app.state.stop_program_events)
            try:
                # A signal before assignment sets interrupted. After it, the handler can also stop the server.
                if not self.interrupted:
                    self.server.run(sockets=[listener])
            finally:
                self.server = None
