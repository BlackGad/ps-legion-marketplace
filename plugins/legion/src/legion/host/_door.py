import asyncio
import contextlib
import logging
import os
from collections.abc import Callable, Iterator
from concurrent.futures import Executor, ThreadPoolExecutor
from functools import partial

from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse
from starlette.routing import Route

from legion.host._api import describe
from legion.host._channel_door import ChannelDoor
from legion.host._dashboard_door import NO_STORE, BodyLimit, DashboardDoor
from legion.host._docs_door import DocsDoor
from legion.host._health import Health
from legion.host._inbox_door import InboxDoor
from legion.host._letter_door import LetterDoor
from legion.host._local_guard import LocalGuard
from legion.host._menu_answers import MenuAnswers
from legion.host._menu_replies import MenuReplies
from legion.host._post_maintenance import PostMaintenance
from legion.host._post_notices import PostNotices
from legion.host._post_refusal import post_refusal, refusal
from legion.host._program_door import ProgramDoor
from legion.host._program_events import ProgramEvents
from legion.host._service_state import ServiceState
from legion.host._skill_channels import SkillChannels
from legion.host._skill_runner import MenuAnswer, SkillRunner
from legion.services.installation._skill_environment import SkillEnvironment
from legion.services.guardians._guardian_caller import GuardianCaller
import legion.services.post.channels as post_channels
import legion.services.post.letters as post_letters
from legion.services.stores import Stores


async def refused(_request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, post_letters.PostError)
    return post_refusal(error)


async def invalid(request: Request, error: Exception) -> Response:
    # FastAPI's own field checks answer in the one error form.
    if isinstance(error, HTTPException) and error.status_code != 400:
        return await http_exception_handler(request, error)
    return refusal(400, "invalid", "Send the fields that this address describes.", NO_STORE)


async def post_work[T](workers: Executor | None, operation: Callable[[], T]) -> T:
    future = asyncio.get_running_loop().run_in_executor(workers, operation)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # A form may close its stage as soon as this call returns.
        with contextlib.suppress(Exception):
            await asyncio.shield(future)
        raise


def available_inbox(post: post_letters.PostServices | None) -> post_letters.OwnerInbox:
    if post is None or not post.index.available:
        raise post_letters.PostError("Post storage is unavailable")
    return post.inbox


def letter_text(post: post_letters.PostServices | None, letter_id: str) -> str:
    return available_inbox(post).letter(letter_id).manifest.text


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
        app = FastAPI(
            openapi_url=None,
            docs_url=None,
            redoc_url=None,
            telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
        )
        channel_door: ChannelDoor | None = None

        def letters() -> post_letters.InboxListing:
            return available_inbox(post).list(post_letters.InboxRequest(action="list"))

        dashboard_worker = resources.enter_context(ThreadPoolExecutor(max_workers=1, thread_name_prefix="dashboard"))
        limits_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dashboard-limits")
        file_worker = resources.enter_context(ThreadPoolExecutor(max_workers=1, thread_name_prefix="dashboard-files"))
        workers = resources.enter_context(ThreadPoolExecutor(max_workers=4, thread_name_prefix="post")) if post is not None else None
        answers = post.owner_answers if post else None
        text = partial(letter_text, post)
        dashboard = DashboardDoor(stores, letters, dashboard_worker, clock, limits_worker=limits_worker, file_worker=file_worker, post_worker=workers, letter_text=text, answers=answers)
        resources.callback(dashboard.token_worker.shutdown)
        resources.callback(dashboard.stop_limits)
        app.add_exception_handler(RequestValidationError, invalid)
        app.add_exception_handler(HTTPException, invalid)
        dashboard.mount(app)
        DocsDoor(stores.home).mount(app)
        app.add_api_route("/limits", dashboard.limits, methods=["GET"], response_class=JSONResponse, include_in_schema=False)

        def stop_events() -> None:
            dashboard.stop_limits()
            events.stop()

        app.state.stop_events = stop_events

        @app.get("/status", response_model=Health, include_in_schema=False)
        async def status() -> Health:
            channels = None
            if channel_door is not None and post is not None and post.index.available:
                # Channel storage shares Post's workers. Service health has its own deadline.
                read = None
                try:
                    read = asyncio.get_running_loop().run_in_executor(workers, channel_door.health)
                    done, _ = await asyncio.wait([read], timeout=0.5)
                    if done:
                        channels = read.result()
                except Exception:
                    logging.getLogger("legion.host").info("Channel health is unavailable")
                finally:
                    if read is not None and not read.cancel() and not read.cancelled():
                        # A request cancelled as the read finishes must still collect its exception.
                        read.exception()
            return state.health.model_copy(update={"post_available": post is not None and post.index.available, "post_error": startup_error, "channels": channels})

        @app.post("/stop", status_code=204, response_class=Response, include_in_schema=False)
        async def shutdown() -> Response:
            dashboard.stop_limits()
            stop()
            return Response(status_code=204)

        # Added first, so it stands behind LocalGuard and reads only accepted calls.
        app.add_middleware(BodyLimit)
        if post is None:
            unavailable = post_refusal(post_letters.PostError(startup_error or "Post storage is unavailable", code="unavailable"))
            app.add_middleware(LocalGuard, state=state, programs=None, dashboard=dashboard)
            app.router.routes.append(Route("/channel", unavailable))
            app.mount("/channel", unavailable)
            app.mount("/post", unavailable)
        else:
            services = post
            work = partial(post_work, workers)
            file_work = partial(post_work, None)

            caller = GuardianCaller(stores.sessions, os.environ)
            letter_door = LetterDoor(stores, caller, work, notices, services.letters, services.orders, services.channels, services.topic_post, services.inbox.ids)
            replies = MenuReplies(services.queue, MenuAnswers(stores, letters).text)
            programs = ProgramDoor(services.channels, services.topics, services.keys, services.channel, services.queue, services.delivery, work, events, replies)
            storage = post_channels.SkillStorage(stores.home, safe)
            environment = SkillEnvironment(stores.home)

            def start_runner(channel: str, answer: MenuAnswer) -> SkillRunner:
                return SkillRunner(services.channels, services.channel, services.queue, services.delivery, channel, library, storage, environment, answer, work, file_work, events.change)

            skills = SkillChannels(services.channels, work, replies, library, storage, environment, start_runner, clock)
            maintenance = PostMaintenance(work, services.maintain, events, replies, skills)
            app.router.lifespan_context = maintenance.lifespan
            app.add_middleware(LocalGuard, state=state, programs=programs, dashboard=dashboard)
            app.add_exception_handler(post_letters.PostError, refused)
            letter_door.mount(app)

            @app.post("/post/proof", status_code=204, response_class=Response, include_in_schema=False)
            async def proof() -> Response:
                await work(services.letters.prove)
                return Response(status_code=204)

            InboxDoor(letter_door.verify, work, notices, stores.guardians, services.inbox, services.queue).mount(app)
            programs.mount(app)
            skills.mount(app)
            channel_door = ChannelDoor(services.channels, services.topics, services.keys, services.queue, services.history, services.orders, programs, state.address, skills)
            channel_door.mount(app)
        describe(app, state.health.version)
        yield app
