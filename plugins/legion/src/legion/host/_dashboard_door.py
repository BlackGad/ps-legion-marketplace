import asyncio
from collections.abc import Callable
from concurrent.futures import Executor
from importlib.resources import files
from secrets import token_hex

from fastapi import FastAPI, Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from legion.console._style import DASHBOARD_COLORS
from legion.reports._answer import Answer
from legion.reports._dashboard import DashboardGroup, DashboardReport
from legion.reports._report import ReportError
from legion.services.post.letters import InboxListing
from legion.services.stores import Stores

ASSETS = files("legion.host")
PALETTE = "".join(f"--{role}:{color};" for role, color in DASHBOARD_COLORS.items())
PAGE = (
    ASSETS.joinpath("dashboard.html")
    .read_text("utf-8")
    .replace("{style}", ASSETS.joinpath("dashboard.css").read_text("utf-8"))
    .replace("{palette}", PALETTE)
    .replace("{script}", ASSETS.joinpath("dashboard.js").read_text("utf-8"))
)

NO_STORE = {"Cache-Control": "no-store"}


class DashboardDoor:
    def __init__(self, stores: Stores, letters: Callable[[], InboxListing], worker: Executor, clock: Callable[[], float]) -> None:
        self.stores = stores
        self.letters = letters
        self.worker = worker
        self.clock = clock
        self.key = f"dv-{token_hex(32)}"
        self.codes: dict[str, float] = {}
        self.pending: asyncio.Future[Response] | None = None

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/dashboard", self.page, methods=["GET"], response_class=HTMLResponse)
        app.add_api_route("/dashboard/code", self.grant, methods=["GET"])
        app.add_api_route("/dashboard/key", self.exchange, methods=["GET"])
        app.add_api_route("/dashboard/view", self.view, methods=["GET"], response_class=JSONResponse)

    async def grant(self) -> JSONResponse:
        if len(self.codes) == 8:
            del self.codes[next(iter(self.codes))]
        code = f"dc-{token_hex(32)}"
        self.codes[code] = self.clock() + 30
        return JSONResponse({"code": code}, headers=NO_STORE)

    async def exchange(self, request: Request) -> Response:
        expires = self.codes.pop(request.headers["authorization"].removeprefix("Bearer "), None)
        if expires is None or expires <= self.clock():
            return Response(status_code=403, headers=NO_STORE)
        return JSONResponse({"key": self.key}, headers=NO_STORE)

    async def page(self) -> HTMLResponse:
        nonce = token_hex(16)
        policy = (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "style-src-attr 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        )
        return HTMLResponse(PAGE.replace("{nonce}", nonce), headers=NO_STORE | {"Content-Security-Policy": policy, "Referrer-Policy": "no-referrer"})

    async def view(self, request: Request) -> Response:
        query = request.query_params
        by = query.get("by", "guardian")
        if by not in ("guardian", "project"):
            return Response(status_code=400, headers=NO_STORE)
        if self.pending is not None and not self.pending.done():
            # The tab tries on its next tick. No second read waits in the worker.
            return Response(status_code=202, headers=NO_STORE)
        started = self.clock()
        self.pending = asyncio.get_running_loop().run_in_executor(self.worker, self.render, by, query.get("project"))
        response = await asyncio.shield(self.pending)
        response.headers["Dashboard-Read-Ms"] = str(round((self.clock() - started) * 1000))
        return response

    def render(self, by: DashboardGroup, project_id: str | None) -> Response:
        report = DashboardReport(self.stores, self.letters, by=by)
        try:
            reading = report.read(project_id=project_id)
        except ReportError:
            return Response(status_code=500, headers=NO_STORE)
        if project_id is not None and reading.data.project is None:
            return Response(status_code=404, headers=NO_STORE)
        data = reading.data.model_dump(mode="json", by_alias=True, exclude={"project": {"letters": {"__all__": {"first_line", "note"}}}})
        answer = Answer(ok=True, data=data, warnings=reading.warnings)
        return JSONResponse(answer.model_dump(), headers=NO_STORE | {"X-Content-Type-Options": "nosniff"})
