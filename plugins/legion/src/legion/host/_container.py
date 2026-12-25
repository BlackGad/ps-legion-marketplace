import sys
from collections.abc import Callable, Iterator
from functools import partial
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Optional

from ps.di import DI
from ps.service import Service, ServiceError

from legion.core import _home
from legion.core._place import repository_root
from legion.core._service_contract import COMMAND_FAILED, login_fenced
from legion.host._commands import HostCommands
from legion.host._host import Host
from legion.host._host_client import HostClient
from legion.host._post_door import PostDoor
from legion.host._post_notices import PostNotices
from legion.host._result import Result
from legion.host._runner import Runner
from legion.host._server import ServerRunner
from legion.host._service_folder import ServiceFolder
from legion.host._system_safe import SystemSafe
from legion.services.post.channels import Safe
from legion.services.post.letters import Post, register_post
from legion.services.sessions._wake import nudge
from legion.services.stores import Stores


def build_container(home: Path) -> DI:
    container = DI()
    container.register(ServiceFolder).factory(ServiceFolder, home)
    container.register(Stores).factory(Stores, home)

    @contextmanager
    def open_post(entries_ready: Callable[[str], None], notices: PostNotices) -> Iterator[Post]:
        with DI() as resources:
            stores = container.require(Stores)
            register_post(
                resources,
                home,
                stores.sessions.session_exists,
                guardian_exists=lambda guardian: stores.guardians.guardian_profile(guardian).is_file(),
                repository_root=partial(repository_root, home=home),
                letter_notice=notices.start,
                entries_ready=entries_ready,
            )
            yield resources.require(Post)

    def open_door(entries_ready: Callable[[str], None]) -> AbstractContextManager[PostDoor]:
        stores = container.require(Stores)
        notices = PostNotices(stores.sessions, nudge)
        return PostDoor.open(stores, lambda: open_post(entries_ready, notices), notices=notices)

    container.register(Safe).factory(SystemSafe)
    container.register(Runner).factory(ServerRunner, open_door, safe=container.require(Safe))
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
