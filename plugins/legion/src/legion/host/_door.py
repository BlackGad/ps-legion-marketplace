from collections.abc import Callable
from secrets import compare_digest
from typing import Protocol

from fastapi import FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from legion.host._host import Health, ServiceState


class Door(Protocol):
    def __call__(self, state: ServiceState, stop: Callable[[], None], /) -> FastAPI: ...


def make_app(state: ServiceState, stop: Callable[[], None]) -> FastAPI:
    app = FastAPI(
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
        telemetry={"tracing": False, "metrics": False, "logs": False, "auto_configure": False},
    )
    address = state.address
    authorization = state.authorization.encode("ascii")

    @app.middleware("http")
    async def guard(request: Request, next_request: RequestResponseEndpoint) -> Response:
        supplied = request.headers.getlist("authorization")
        if "origin" in request.headers or request.headers.getlist("host") != [address] or len(supplied) != 1 or not compare_digest(supplied[0].encode("latin-1"), authorization):
            return Response(status_code=403)
        return await next_request(request)

    @app.api_route("/status", methods=["GET", "HEAD"], response_model=Health)
    async def status() -> Health:
        return state.health

    @app.post("/stop", status_code=204, response_class=Response)
    async def shutdown() -> Response:
        stop()
        return Response(status_code=204)

    return app
