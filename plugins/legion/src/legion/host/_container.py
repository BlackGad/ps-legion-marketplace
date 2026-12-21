import sys
from pathlib import Path
from typing import Optional

from ps.di import DI
from ps.service import Service, ServiceError

from legion.core import _home
from legion.core._service_contract import login_fenced
from legion.host._commands import HostCommands, Result
from legion.host._host import Host, Runner
from legion.host._host_client import HostClient
from legion.host._server import ServerRunner
from legion.host._service_folder import ServiceFolder


def build_container(home: Path) -> DI:
    container = DI()
    container.register(ServiceFolder).factory(ServiceFolder, home)
    container.register(Runner).implementation(ServerRunner)
    container.register(Host).implementation(Host)
    container.register(HostClient).implementation(HostClient)
    digest = _home.repo_key(home).rsplit("-", 1)[-1]
    command = [sys.executable, "-m", "legion.host", "run", "--home", str(home)]

    def login_service() -> Service:
        if login_fenced():
            raise ServiceError("Login start is disabled in this test")
        return Service(f"org.legion.host.{digest}", command, "Legion service at login")

    container.register(Service).factory(login_service)
    # Resolve Service lazily so % in paths or an unsupported OS cannot block run.
    container.register(HostCommands).factory(lambda: HostCommands(container.require(Host), container.require(HostClient), container.require(ServiceFolder), lambda: container.require(Service)))
    return container


def execute(command: str, selected: Optional[Path]) -> Result:
    try:
        home = _home.resolve_directory(_home.legion_home(_home.selected_home(selected)))
        with build_container(home) as container:
            commands = container.require(HostCommands)
            return getattr(commands, command)()
    except KeyboardInterrupt:
        return Result(code=1 if command == "run" else 2, message="Legion service command was interrupted")
    except OSError:
        return Result(code=1 if command == "run" else 2, message="Legion service command is unavailable")
