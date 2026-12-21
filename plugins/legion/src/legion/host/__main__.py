import argparse
import sys
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from secrets import token_hex

from ps.di import DI
from ps.service import Service

from legion.core._home import (
    legion_home,
    repo_key,
    resolve_directory,
    selected_home,
)
from legion.host._commands import HostCommands
from legion.host._host import (
    Clock,
    HomePaths,
    Host,
    KeySource,
    Log,
    Result,
    Runner,
    ServiceLock,
    StateStore,
)
from legion.host._log import ServiceLog
from legion.host._server import ServerRunner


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
    # Resolve Service lazily so % in paths or an unsupported OS cannot block run.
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
