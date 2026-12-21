import argparse
import logging
import os
import signal
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from functools import partial
from importlib.metadata import version
from logging.handlers import RotatingFileHandler
from pathlib import Path
from secrets import token_hex
from types import FrameType
from typing import Optional

import httpx
import uvicorn
from ps.di import DI

from legion.core._home import legion_home, selected_home
from legion.core._process import process_info
from legion.host._door import Door, make_app
from legion.host._host import (
    LOOPBACK,
    SHUTDOWN_SECONDS,
    Clock,
    HomePaths,
    Host,
    KeySource,
    Log,
    Result,
    Runner,
    ServiceLock,
    ServiceState,
    StateStore,
)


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
    def __init__(self, door: Door) -> None:
        self.door = door
        self.server: Optional[Server] = None
        self.interrupted = False

    @contextmanager
    def handle_interrupts(self) -> Iterator[None]:
        self.interrupted = False
        previous = {sig: signal.signal(sig, self._interrupt) for sig in (signal.SIGINT, signal.SIGTERM)}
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
        if self.interrupted:
            return

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((LOOPBACK, 0))
            port = int(listener.getsockname()[1])
            state = make_state(port)
            config = uvicorn.Config(
                self.door(state, self._stop),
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
                if not self.interrupted:
                    self.server.run(sockets=[listener])
            finally:
                self.server = None


class ServiceLog:
    def __init__(self, paths: HomePaths) -> None:
        self.path = paths.log

    def __call__(self, message: str) -> None:
        handler = RotatingFileHandler(self.path, maxBytes=64 * 1024, backupCount=1, encoding="utf-8")
        try:
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            handler.handle(logging.LogRecord("legion.host", logging.INFO, "", 0, message, (), None))
        finally:
            handler.close()


def build_container(home: Path) -> DI:
    container = DI()
    container.register(HomePaths).factory(HomePaths, home)
    container.register(Clock).factory(lambda: partial(datetime.now, UTC))
    container.register(KeySource).factory(lambda: partial(token_hex, 32))
    container.register(Log).implementation(ServiceLog)
    container.register(StateStore).implementation(StateStore)
    container.register(ServiceLock).implementation(ServiceLock)
    container.register(Door).factory(lambda: make_app)
    container.register(Runner).implementation(ServerRunner)
    container.register(Host).implementation(Host)
    return container


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m legion.host")
    parser.add_argument("command", choices=("run", "status", "stop"))
    args = parser.parse_args()
    try:
        host = build_container(legion_home(selected_home(None))).resolve(Host)
        assert host is not None
        if args.command == "run":
            process = process_info(os.getpid())
            result = host.run(process=process, version=version("legion")) if process is not None else Result(code=1, message="Legion service could not identify its process")
        else:
            with httpx.Client(timeout=1, trust_env=False) as client:
                result = host.status(client) if args.command == "status" else host.stop(client)
    except (OSError, KeyboardInterrupt):
        result = Result(code=1, message="Legion service command was interrupted or unavailable")
    print(result.message)
    return result.code


if __name__ == "__main__":
    raise SystemExit(main())
