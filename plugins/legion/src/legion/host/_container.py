import contextlib
import sys
from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
from time import monotonic, time
from typing import Optional

from fastapi import FastAPI
from ps.di import DI
from ps.service import Service, ServiceError

from legion.core import _home
from legion.core._place import repository_root
from legion.core._service_contract import COMMAND_FAILED, login_fenced
from legion.core._stop_event import registered_launcher
from legion.host._commands import HostCommands
from legion.host._door import open_app
from legion.host._host import Host
from legion.host._host_client import HostClient
from legion.host._post_notices import PostNotices
from legion.host._program_events import ProgramEvents
from legion.host._result import Result
from legion.host._runner import Runner
from legion.host._server import ServerRunner
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.host._system_safe import SystemSafe
import legion.services.post.channels as post_channels
import legion.services.post.letters as post_letters
from legion.services.repository._repository import PROJECT_FILE
from legion.services.sessions._wake import wake
from legion.services.stores import Stores


def known_address(stores: Stores, mailbox: post_letters.Mailbox) -> bool:
    try:
        if mailbox.guardian is not None:
            return stores.guardians.guardian_profile(mailbox.guardian).is_file()
        return mailbox.repository is not None and (mailbox.repository / PROJECT_FILE).is_file()
    except (OSError, ValueError):
        return False


def session_activity(stores: Stores, session: str) -> datetime | None:
    try:
        return stores.sessions.read(session).last_activity
    except (OSError, ValueError):
        return None


def build_container(home: Path) -> DI:
    container = DI()
    container.register(ServiceFolder).factory(ServiceFolder, home)
    container.register(Stores).factory(Stores, home)

    def start_app(state: ServiceState, stop: Callable[[], None], events: ProgramEvents) -> contextlib.AbstractContextManager[FastAPI]:
        stores = container.require(Stores)
        notices = PostNotices(stores.sessions, wake, lambda launch: registered_launcher(home, launch) is not None)
        factory = post_letters.open_post(
            home,
            session_exists=stores.sessions.session_exists,
            known=partial(known_address, stores),
            activity=partial(session_activity, stores),
            clock=time,
            guardian_exists=lambda guardian: stores.guardians.guardian_profile(guardian).is_file(),
            repository_root=partial(repository_root, home=home),
            letter_notice=notices.start,
            planned_notice=notices.planned,
            answer_notice=notices.answer,
            entries_ready=events.signal,
            messages_per_minute=60,
            waiting_per_topic=1000,
        )
        return open_app(state, stop, stores, factory, notices, events, post_channels.SkillLibrary(), container.require(post_channels.Safe), monotonic)

    container.register(post_channels.Safe).factory(SystemSafe)
    container.register(Runner).factory(ServerRunner, start_app)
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
