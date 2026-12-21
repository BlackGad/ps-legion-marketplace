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
from ps.service import Service, ServiceError, ServiceStatus

from legion.core._home import (
    legion_home,
    repo_key,
    resolve_directory,
    selected_home,
)
from legion.host._door import make_app
from legion.host._host import (
    LOOPBACK,
    SHUTDOWN_SECONDS,
    STOPPED,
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


LOGIN_LABELS = {
    ServiceStatus.REGISTERED: "enabled",
    ServiceStatus.NOT_REGISTERED: "disabled",
    ServiceStatus.OUTDATED: "outdated",
    None: "unavailable",
}


class HostCommands:
    def __init__(self, host: Host, service: Callable[[], Service]) -> None:
        self.host = host
        self.service = service

    def run(self) -> Result:
        return self.host.run(pid=os.getpid(), version=version("legion"))

    def status(self) -> Result:
        with httpx.Client(timeout=1, trust_env=False) as client:
            result = self.host.status(client)
        return Result(code=result.code, message=f"{result.message}\nStart at login: {LOGIN_LABELS[self._login_status()]}")

    def _login_status(self) -> ServiceStatus | None:
        try:
            return self.service().status()
        except (ServiceError, ValueError):
            return None

    def register(self) -> Result:
        self.host.paths.check()
        try:
            service = self.service()
            if self.host.lock.held():
                status = service.status()
                if status is ServiceStatus.REGISTERED:
                    return Result(code=0, message="skip: Legion service login entry (already registered)")
                if status is ServiceStatus.NOT_REGISTERED:
                    return Result(code=2, message="Stop the running Legion service before registering login start")
                stopped = self.stop()
                if stopped.code != 0:
                    return stopped
            service.register()
        except ValueError:
            return Result(code=2, message="The login manager cannot store the Legion service command. Check the home and Python paths.")
        except ServiceError:
            return Result(code=2, message="Legion service could not be registered to start at login")
        return Result(code=0, message="Legion service registered to start at login")

    def stop(self) -> Result:
        return self._shutdown(remove=False)

    def unregister(self) -> Result:
        return self._shutdown(remove=True)

    def _shutdown(self, *, remove: bool) -> Result:
        self.host.paths.check()
        with httpx.Client(timeout=1, trust_env=False) as client:
            stopped = self.host.stop(client)
        removed = False
        try:
            service = self.service()
            if remove:
                removed = service.unregister()
            else:
                service.stop()
        except (ServiceError, ValueError):
            if remove:
                return Result(code=2, message="Legion service could not be removed from login start")
            # A hand-started host can finish even without a usable login entry.
            if stopped.code != 0 or self._login_status() in (ServiceStatus.REGISTERED, ServiceStatus.OUTDATED):
                return Result(code=2, message="Legion service login stop could not be confirmed")
        if self.host.lock.held():
            return stopped if stopped.code != 0 else Result(code=2, message="Legion service did not stop in time")
        if remove:
            if removed:
                return Result(code=0, message="Legion service removed from login start")
            return Result(code=0, message="skip: Legion service login entry (already removed)")
        return stopped if stopped.code == 0 else STOPPED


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
    digest = repo_key(home).rsplit("-", 1)[-1]
    command = [sys.executable, "-m", "legion.host", "run", "--home", str(home)]
    container.register(Service).factory(lambda: Service(f"org.legion.host.{digest}", command, "Legion service at login"))
    container.register(HostCommands).factory(HostCommands, service=lambda: container.require(Service))
    return container


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m legion.host")
    parser.add_argument("command", choices=("run", "status", "stop", "register", "unregister"))
    parser.add_argument("--home", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    try:
        home = resolve_directory(legion_home(selected_home(args.home)))
        with build_container(home) as container:
            commands = container.require(HostCommands)
            result = getattr(commands, args.command)()
    except KeyboardInterrupt:
        result = Result(code=1 if args.command == "run" else 2, message="Legion service command was interrupted")
    except OSError:
        result = Result(code=1 if args.command == "run" else 2, message="Legion service command is unavailable")
    print(result.message)
    return result.code


if __name__ == "__main__":
    raise SystemExit(main())
