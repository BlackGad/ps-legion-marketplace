import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from time import monotonic, time
from typing import Optional

from fastapi import FastAPI, Request, Response
from ps.di import DI
from ps.service import Service, ServiceError
from starlette.responses import JSONResponse

from legion.core import _home
from legion.core._place import repository_root
from legion.core._service_contract import COMMAND_FAILED, login_fenced
from legion.host._channel_door import ChannelDoor
from legion.host._commands import HostCommands
from legion.host._health import Health
from legion.host._host import Host
from legion.host._host_client import HostClient
from legion.host._inbox_door import InboxDoor
from legion.host._letter_door import LetterDoor
from legion.host._local_guard import LocalGuard
from legion.host._menu_answers import MenuAnswers
from legion.host._menu_replies import MenuReplies
from legion.host._post_maintenance import PostMaintenance
from legion.host._post_notices import PostNotices
from legion.host._post_refusal import post_refusal
from legion.host._program_door import ProgramDoor
from legion.host._program_events import ProgramEvents
from legion.host._result import Result
from legion.host._runner import Runner
from legion.host._server import ServerRunner
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.host._skill_channels import SkillChannels
from legion.host._system_safe import SystemSafe
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.post import channels as post_channels
from legion.services.post import letters as post_letters
from legion.services.repository._repository import PROJECT_FILE
from legion.services.sessions._wake import nudge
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
        notices = PostNotices(stores.sessions, nudge)
        factory = post_letters.open_post(
            home,
            session_exists=stores.sessions.session_exists,
            known=partial(known_address, stores),
            activity=partial(session_activity, stores),
            clock=time,
            guardian_exists=lambda guardian: stores.guardians.guardian_profile(guardian).is_file(),
            repository_root=partial(repository_root, home=home),
            letter_notice=notices.start,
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


async def refused(_request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, post_letters.PostError)
    return post_refusal(error)


async def post_work[T](workers: Executor, operation: Callable[[], T]) -> T:
    future = asyncio.get_running_loop().run_in_executor(workers, operation)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # A form may close its stage as soon as this call returns.
        with contextlib.suppress(Exception):
            await asyncio.shield(future)
        raise


@contextlib.contextmanager
def open_app(
    state: ServiceState,
    stop: Callable[[], None],
    stores: Stores,
    opening: contextlib.AbstractContextManager[post_letters.PostServices | None],
    notices: PostNotices,
    events: ProgramEvents,
    library: post_channels.SkillLibrary,
    safe: post_channels.Safe,
    clock: Callable[[], float],
) -> Iterator[FastAPI]:
    with contextlib.ExitStack() as resources:
        startup_error = None
        try:
            post = resources.enter_context(opening)
        except post_letters.PostError as error:
            post = None
            startup_error = str(error)
            logging.getLogger("legion.host").info("Post storage is unavailable")
        workers = resources.enter_context(ThreadPoolExecutor(max_workers=4, thread_name_prefix="post"))
        work = partial(post_work, workers)

        def available() -> bool:
            return post is not None and post.index.available

        def require[T](get: Callable[[post_letters.PostServices], T]) -> Callable[[], T]:
            def checked() -> T:
                if post is None or not post.index.available:
                    raise post_letters.PostError(startup_error or "Post storage is unavailable", code="unavailable")
                return get(post)

            return checked

        caller = GuardianCaller(stores.sessions, os.environ)
        channels = require(lambda post: post.channels)
        topics = require(lambda post: post.topics)
        queue = require(lambda post: post.queue)
        mailbox = require(lambda post: post.channel)
        delivery = require(lambda post: post.delivery)
        keys = require(lambda post: post.keys)
        history = require(lambda post: post.history)
        orders = require(lambda post: post.orders)
        topic_post = require(lambda post: post.topic_post)
        owner_inbox = require(lambda post: post.inbox)

        def letters() -> post_letters.InboxListing:
            return owner_inbox().list(post_letters.InboxRequest(action="list"))

        letter_door = LetterDoor(stores, caller, work, notices, require(lambda post: post.letters), orders, channels, topic_post, history, lambda: owner_inbox().ids())
        inbox_door = InboxDoor(letter_door.verify, work, notices, stores.guardians, owner_inbox, queue)
        replies = MenuReplies(queue, MenuAnswers(stores, letters).text)
        programs = ProgramDoor(channels, topics, keys, mailbox, queue, delivery, work, events, replies)
        storage = post_channels.SkillStorage(stores.home, safe)

        def start_runner(channel: str, answer: post_channels.MenuAnswer) -> post_channels.SkillRunner:
            return post_channels.SkillRunner(channels(), mailbox(), queue(), delivery(), channel, library, storage, answer, work, events.change)

        skills = SkillChannels(channels, work, available, replies, library, storage, start_runner, clock)
        maintenance = PostMaintenance(stores.home, notices, work, post.maintain if post is not None else None, events, replies, skills)
        app = FastAPI(
            lifespan=maintenance.lifespan,
            openapi_url=None,
            docs_url=None,
            redoc_url=None,
            telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
        )
        app.state.stop_events = maintenance.stop_events
        app.add_middleware(LocalGuard, state=state, programs=programs)
        app.add_exception_handler(post_letters.PostError, refused)
        letter_door.mount(app)
        inbox_door.mount(app)
        programs.mount(app)
        skills.mount(app)
        ChannelDoor(channels, topics, keys, queue, history, orders, programs, state.address, skills).mount(app)

        @app.get("/status", response_model=Health)
        async def status() -> Health:
            return state.health.model_copy(update={"post_available": available(), "post_error": startup_error})

        @app.post("/stop", status_code=204, response_class=Response)
        async def shutdown() -> Response:
            stop()
            return Response(status_code=204)

        yield app
