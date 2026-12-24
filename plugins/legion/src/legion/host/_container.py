import sys
from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Optional

from ps.di import DI
from ps.service import Service, ServiceError

from legion.core import _home
from legion.core._service_contract import COMMAND_FAILED, login_fenced
from legion.host._commands import HostCommands
from legion.host._host import Host
from legion.host._host_client import HostClient
from legion.host._post_door import PostDoor
from legion.host._result import Result
from legion.host._runner import Runner
from legion.host._server import ServerRunner
from legion.host._service_folder import ServiceFolder
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._register import register_guardians
from legion.services.post import Post, register_post
from legion.services.sessions._register import register_sessions
from legion.services.sessions._session_store import SessionStore


def build_container(home: Path) -> DI:
    container = DI()
    container.register(ServiceFolder).factory(ServiceFolder, home)
    register_guardians(container, home)
    register_sessions(container, home)

    @contextmanager
    def open_post() -> Iterator[Post]:
        with DI() as resources:
            register_post(resources, home)
            yield resources.require(Post)

    def runner() -> ServerRunner:
        open_door = partial(
            PostDoor.open,
            home,
            open_post,
            guardian_store=container.require(GuardianStore),
            session_store=container.require(SessionStore),
        )
        return ServerRunner(open_door=open_door)

    container.register(Runner).factory(runner)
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
    container.register(HostCommands).factory(HostCommands, service=lambda: container.require(Service))
    return container


def execute(command: str, selected: Optional[Path]) -> Result:
    try:
        home = _home.resolve_directory(_home.legion_home(_home.selected_home(selected)))
        with build_container(home) as container:
            commands = container.require(HostCommands)
            return getattr(commands, command)()
    except KeyboardInterrupt:
        return Result(code=1 if command == "run" else COMMAND_FAILED, message="Legion service command was interrupted")
    except OSError:
        return Result(code=1 if command == "run" else COMMAND_FAILED, message="Legion service command is unavailable")
