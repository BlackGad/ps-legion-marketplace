from collections.abc import Callable
from time import monotonic
from legion.host._skill_channels import SkillChannels
from legion.services.post._safe import Safe
from legion.services.post._skill_storage import SkillStorage
from legion.services.post._skill_library import SkillLibrary

from fastapi import FastAPI, Response

from legion.host._health import Health
from legion.host._local_guard import LocalGuard
from legion.host._menu_answers import MenuAnswers
from legion.host._menu_replies import MenuReplies
from legion.host._post_door import PostDoor
from legion.host._post_maintenance import PostMaintenance
from legion.host._program_door import ProgramDoor
from legion.host._program_events import ProgramEvents
from legion.host._program_owner import ProgramOwner
from legion.host._service_state import ServiceState
from legion.services.post._inbox_models import InboxListing, InboxRequest


def make_app(
    state: ServiceState,
    stop: Callable[[], None],
    post: PostDoor,
    events: ProgramEvents | None = None,
    *,
    library: SkillLibrary | None = None,
    safe: Safe,
    clock: Callable[[], float] = monotonic,
) -> FastAPI:
    events = events if events is not None else ProgramEvents()

    def letters() -> InboxListing:
        return post.inbox(post.require_post()).list(InboxRequest(action="list"))

    replies = MenuReplies(post.require_post, MenuAnswers(post.stores, letters).text)
    programs = ProgramDoor(post.require_post, post.work, events, replies)
    skills = SkillChannels(post, replies, library or SkillLibrary(), SkillStorage(post.stores.home, safe), clock)
    maintenance = PostMaintenance(post, events, replies, skills)
    app = FastAPI(
        lifespan=maintenance.lifespan,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    app.state.stop_events = maintenance.stop_events
    app.add_middleware(LocalGuard, state=state, programs=programs)
    post.mount(app)
    programs.mount(app)
    skills.mount(app)
    ProgramOwner(post.require_post, programs, state.address, skills).mount(app)

    @app.get("/status", response_model=Health)
    async def status() -> Health:
        return state.health.model_copy(update={"post_available": post.available, "post_error": post.startup_error})

    @app.post("/stop", status_code=204, response_class=Response)
    async def shutdown() -> Response:
        stop()
        return Response(status_code=204)

    return app
