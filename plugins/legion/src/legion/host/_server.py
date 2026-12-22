import logging
import os
import signal
import socket
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager, ExitStack, contextmanager
from functools import partial
from pathlib import Path
from types import FrameType
from typing import Optional

import uvicorn

from legion.host._door import make_app
from legion.host._service_state import LOOPBACK, ServiceState
from legion.host._uvicorn_server import Server
from legion.services.post import Post, PostError


SHUTDOWN_SECONDS = 3


class ServerRunner:
    def __init__(self, home: Path, open_post: Callable[[], AbstractContextManager[Post]]) -> None:
        self.home = home
        self.open_post = open_post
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
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener, ExitStack() as resources:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((LOOPBACK, 0))
            port = int(listener.getsockname()[1])
            state = make_state(port)
            try:
                post = resources.enter_context(self.open_post())
            except PostError:
                post = None
                logging.getLogger("legion.host").info("Post storage is unavailable")
            # The multipart parser's diagnostics can include bytes from a malformed request.
            parser_log = logging.getLogger("python_multipart.multipart")
            resources.callback(setattr, parser_log, "disabled", parser_log.disabled)
            parser_log.disabled = True
            workers = resources.enter_context(ThreadPoolExecutor(max_workers=4, thread_name_prefix="post"))
            config = uvicorn.Config(
                make_app(state, self._stop, home=self.home, post=post, workers=workers),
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
