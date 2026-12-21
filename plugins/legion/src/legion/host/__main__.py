import argparse
import logging
import os
import signal
import socket
import sys
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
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

from legion.core._home import legion_home, resolve_directory, selected_home
from legion.host._door import make_app
from legion.host._host import (
    ALREADY_STOPPED,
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
from legion.host._login import (
    UNREGISTERED,
    Login,
    LoginSettings,
    run_tool,
)
from legion.host._login_linux import SystemdLogin
from legion.host._login_macos import LaunchdLogin
from legion.host._login_windows import TaskSchedulerLogin, supervise, wait_for_host_exit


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


class ServiceLog:
    def __init__(self, paths: HomePaths) -> None:
        self.path = paths.log

    def __call__(self, message: str) -> None:
        with suppress(OSError), closing(RotatingFileHandler(self.path, maxBytes=64 * 1024, backupCount=1, encoding="utf-8")) as handler:
            handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
            handler.handle(logging.LogRecord("legion.host", logging.INFO, "", 0, message, (), None))


def build_container(home: Path) -> DI:
    container = DI()
    container.register(HomePaths).factory(HomePaths, home)
    container.register(Clock).factory(lambda: partial(datetime.now, UTC))
    container.register(KeySource).factory(lambda: partial(token_hex, 32))
    container.register(Log).implementation(ServiceLog)
    container.register(StateStore).implementation(StateStore)
    container.register(ServiceLock).implementation(ServiceLock)
    container.register(Runner).implementation(ServerRunner)
    container.register(Host).implementation(Host)
    return container


def login_entry(settings: LoginSettings) -> Optional[Login]:
    if sys.platform == "win32":
        return TaskSchedulerLogin(settings, run_tool)
    if sys.platform == "darwin":
        return LaunchdLogin(settings, Path.home(), os.getuid(), run_tool)
    if sys.platform == "linux":
        config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        return SystemdLogin(settings, config if config.is_absolute() else Path.home() / ".config", run_tool)
    return None


def login_status(login: Optional[Login]) -> str:
    try:
        if login is not None:
            return login.status()
    except OSError:
        pass
    return "unavailable"


def stop_service(host: Host, login: Optional[Login], settings: LoginSettings) -> Result:
    host.paths.check()
    with httpx.Client(timeout=1, trust_env=False) as client:
        result = host.stop(client)
        if login is not None:
            login_result = login.stop()
            if login_result.code != 0:
                return login_result
            # A restart can cross the first stop. On Windows the task can also leave its child.
            confirmed = host.stop(client)
            if confirmed != ALREADY_STOPPED or result.code != 0:
                result = confirmed
    if result.code == 0 and sys.platform == "win32" and not wait_for_host_exit(settings):
        return Result(code=2, message="Legion service process exit could not be confirmed")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m legion.host")
    parser.add_argument("command", choices=("run", "status", "stop", "register", "unregister"))
    parser.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--supervise", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        home = resolve_directory(legion_home(selected_home(args.home)))
        settings = LoginSettings(home, Path(sys.executable))
        if args.supervise:
            if sys.platform != "win32" or args.command != "run":
                parser.error("--supervise is for the Windows login task")
            return supervise(settings)
        host = build_container(home).require(Host)
        login = login_entry(settings) if args.command != "run" else None
        if args.command == "run":
            result = host.run(pid=os.getpid(), version=version("legion"))
        elif args.command in ("register", "unregister"):
            if login is None:
                result = Result(code=2, message="Legion service login start is unavailable on this system")
            elif args.command == "register":
                host.paths.check()
                result = login.register(running=host.lock.held())
            else:
                result = login.unregister()
                if result == UNREGISTERED and sys.platform == "win32":
                    # Confirm shutdown even if the scheduler stopped only its action process.
                    with httpx.Client(timeout=1, trust_env=False) as client:
                        stopped = host.stop(client)
                    if stopped.code != 0:
                        result = Result(code=2, message="Legion login entry was removed but the service stop could not be confirmed")
        elif args.command == "status":
            with httpx.Client(timeout=1, trust_env=False) as client:
                result = host.status(client)
            result = Result(code=result.code, message=f"{result.message}\nStart at login: {login_status(login)}")
        else:
            result = stop_service(host, login, settings)
    except KeyboardInterrupt:
        result = Result(code=1 if args.command == "run" else 2, message="Legion service command was interrupted")
    except OSError:
        result = Result(code=2 if args.command in ("stop", "register", "unregister") else 1, message="Legion service command is unavailable")
    print(result.message)
    return result.code


if __name__ == "__main__":
    raise SystemExit(main())
