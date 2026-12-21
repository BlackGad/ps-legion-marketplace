import argparse
import logging
import os
import signal
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.metadata import version
from logging.handlers import RotatingFileHandler
from pathlib import Path
from secrets import token_hex
from types import FrameType

import httpx
import uvicorn

from legion.core._home import legion_home, selected_home
from legion.core._process import process_info
from legion.host._host import (
    LOOPBACK,
    SHUTDOWN_SECONDS,
    Door,
    Host,
    Result,
)


def _run(host: Host) -> Result:
    process = process_info(os.getpid())
    if process is None:
        return Result(code=1, message="Legion service could not identify its process")

    interrupted = False
    server: uvicorn.Server | None = None

    def interrupt(_sig: int, _frame: FrameType | None) -> None:
        nonlocal interrupted
        interrupted = True
        if server is not None:
            server.should_exit = True

    def serve(door: Door, ready: Callable[[int], None]) -> None:
        nonlocal server

        class Server(uvicorn.Server):
            @contextmanager
            def capture_signals(self) -> Iterator[None]:
                # Keep our handlers in place until state cleanup and lock release finish.
                yield

            async def startup(self, sockets: list[socket.socket] | None = None) -> None:
                await super().startup(sockets)
                if self.started and not self.should_exit:
                    ready(port)
                    print("Legion service started", flush=True)

        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if os.name == "nt":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((LOOPBACK, 0))
            port = int(listener.getsockname()[1])
            config = uvicorn.Config(
                door(port, lambda: interrupt(0, None)),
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
            server = Server(config)
            server.should_exit = interrupted
            if not server.should_exit:
                server.run(sockets=[listener])

    def log(message: str) -> None:
        handler = RotatingFileHandler(host.log_path, maxBytes=64 * 1024, backupCount=1, encoding="utf-8")
        try:
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            handler.handle(logging.LogRecord("legion.host", logging.INFO, "", 0, message, (), None))
        finally:
            handler.close()

    previous = {sig: signal.signal(sig, interrupt) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        return host.run(process=process, version=version("legion"), clock=lambda: datetime.now(UTC), key_source=lambda: token_hex(32), log=log, serve=serve)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m legion.host")
    parser.add_argument("command", choices=("run", "status", "stop"))
    args = parser.parse_args()
    try:
        home: Path = legion_home(selected_home(None))
        host = Host(home)
        if args.command == "run":
            result = _run(host)
        else:
            with httpx.Client(timeout=1, trust_env=False) as client:
                result = host.status(client) if args.command == "status" else host.stop(client)
    except (OSError, KeyboardInterrupt):
        result = Result(code=1, message="Legion service command was interrupted or unavailable")
    print(result.message)
    return result.code


if __name__ == "__main__":
    raise SystemExit(main())
