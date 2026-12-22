from collections.abc import Callable
from concurrent.futures import Executor
from pathlib import Path
from secrets import compare_digest

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from legion.host._health import Health
from legion.host._post_door import PostDoor
from legion.host._service_state import ServiceState
from legion.services.post import Post


def make_app(state: ServiceState, stop: Callable[[], None], *, home: Path, post: Post | None = None, workers: Executor | None = None) -> FastAPI:
    app = FastAPI(
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    address = state.address
    authorization = state.authorization.encode("ascii")
    PostDoor(home, post, workers).mount(app)

    @app.middleware("http")
    async def guard(request: Request, next_request: RequestResponseEndpoint) -> Response:
        supplied = request.headers.getlist("authorization")
        if "origin" in request.headers or request.headers.getlist("host") != [address] or len(supplied) != 1 or not compare_digest(supplied[0].encode("latin-1"), authorization):
            return Response(status_code=403)
        return await next_request(request)

    @app.get("/status", response_model=Health)
    async def status() -> Health:
        return state.health.model_copy(update={"post_available": post is not None and post.available})

    @app.post("/stop", status_code=204, response_class=Response)
    async def shutdown() -> Response:
        stop()
        return Response(status_code=204)

    return app
