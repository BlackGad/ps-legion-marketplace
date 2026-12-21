import logging
import os
import signal
import socket
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
from types import FrameType
from typing import Optional

import uvicorn

from legion.host._door import make_app
from legion.host._host import LOOPBACK, SHUTDOWN_SECONDS, ServiceState


class Server(uvicorn.Server):
    def __init__(self, config: uvicorn.Config, ready: Callable[[], None]) -> None:
        super().__init__(config)
        self.ready = ready

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        # Keep the runner's handlers installed through state cleanup and lock release.
        yield

    async def startup(self, sockets: Optional[list[socket.socket]] = None) -> None:
        await super().startup(sockets)
        if self.started and not self.should_exit:
            self.ready()
            print("Legion service started", flush=True)


class ServerRunner:
    def __init__(self) -> None:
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

    def serve(self, make_state: Callable[[int], ServiceState], ready: Callable[[ServiceState], None]) -> None:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((LOOPBACK, 0))
            port = int(listener.getsockname()[1])
            state = make_state(port)
            config = uvicorn.Config(
                make_app(state, self._stop),
                host=LOOPBACK,
                port=port,
                lifespan="off",
                ws="none",
                proxy_headers=False,
                access_log=False,
                log_config=None,
                log_level=logging.CRITICAL,
                timeout_graceful_shutdown=SHUTDOWN_SECONDS,
            )
            self.server = Server(config, partial(ready, state))
            try:
                # A signal before assignment sets interrupted. After it, the handler can also stop the server.
                if not self.interrupted:
                    self.server.run(sockets=[listener])
            finally:
                self.server = None
