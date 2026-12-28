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
from fastapi import FastAPI

from legion.core._service_contract import LOOPBACK, SHUTDOWN_SECONDS
from legion.host._program_events import ProgramEvents
from legion.host._runner import Ready
from legion.host._service_state import ServiceState
from legion.host._uvicorn_server import Server


def _port_answers(port: int) -> bool:
    try:
        with socket.create_connection((LOOPBACK, port), timeout=0.5):
            return True
    except OSError:
        return False


@contextmanager
def _listen(port: int) -> Iterator[socket.socket]:
    # A specific-address bind can succeed even if a wildcard listener already answers.
    if port and _port_answers(port):
        raise OSError("Service port already answers")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((LOOPBACK, port))
        listener.listen()
        yield listener


class ServerRunner:
    def __init__(self, open_app: Callable[[ServiceState, Callable[[], None], ProgramEvents], AbstractContextManager[FastAPI]]) -> None:
        self.open_app = open_app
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

    def serve(self, make_state: Callable[[int], ServiceState], ready: Ready, preferred_port: int | None) -> None:
        with ExitStack() as resources:
            try:
                listener = resources.enter_context(_listen(preferred_port or 0))
            except OSError:
                if preferred_port is None:
                    raise
                listener = resources.enter_context(_listen(0))
            port = int(listener.getsockname()[1])
            state = make_state(port)
            if preferred_port is not None and preferred_port != port:
                state.health.port_warning = f"At the last start port {preferred_port} was taken or blocked. Using port {port}."
            events = ProgramEvents()
            app = resources.enter_context(self.open_app(state, self._stop, events))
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
            self.server = Server(config, partial(ready, state), app.state.stop_events)
            try:
                # A signal before assignment sets interrupted. After it, the handler can also stop the server.
                if not self.interrupted:
                    self.server.run(sockets=[listener])
            finally:
                self.server = None
