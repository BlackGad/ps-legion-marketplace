import asyncio
import json
from collections.abc import Callable
from concurrent.futures import Executor
from datetime import UTC, datetime
from importlib.resources import files
from secrets import token_hex

from fastapi import FastAPI, Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from legion.console._style import DASHBOARD_COLORS
from legion.reports._answer import Answer
from legion.reports._dashboard import DashboardReport
from legion.reports._dashboard_work import browser_work
from legion.reports._limits import LimitsReport
from legion.reports._limits_view import (
    RESET_COUNTDOWN,
    RESET_UNITS,
    BrowserSubscription,
    browser_limits,
)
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
    .replace('"{resetCountdown}"', json.dumps(RESET_COUNTDOWN))
    .replace('["{resetUnits}"]', json.dumps(RESET_UNITS))
)

NO_STORE = {"Cache-Control": "no-store"}
VIEW_ROUTES = frozenset({"/dashboard/view", "/dashboard/limits"})
LIMITS_TTL = 300


class DashboardDoor:
    def __init__(self, stores: Stores, letters: Callable[[], InboxListing], worker: Executor, clock: Callable[[], float], *, limits_worker: Executor) -> None:
        self.stores = stores
        self.letters = letters
        self.worker = worker
        self.clock = clock
        self.key = f"dv-{token_hex(32)}"
        self.codes: dict[str, float] = {}
        self.pending: asyncio.Future[Response] | None = None
        self.limits_worker = limits_worker
        self.limits_pending = False
        self.limits_expires = clock()
        self.limits_read_at: datetime | None = None
        self.subscriptions: list[BrowserSubscription] | None = None
        self.limits_failed = False

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/dashboard", self.page, methods=["GET"], response_class=HTMLResponse)
        app.add_api_route("/dashboard/code", self.grant, methods=["GET"])
        app.add_api_route("/dashboard/key", self.exchange, methods=["GET"])
        app.add_api_route("/dashboard/view", self.view, methods=["GET"], response_class=JSONResponse)
        app.add_api_route("/dashboard/limits", self.limits, methods=["GET"], response_class=JSONResponse)

    async def limits(self) -> Response:
        if not self.limits_pending and self.clock() >= self.limits_expires:
            pending = asyncio.get_running_loop().run_in_executor(self.limits_worker, self.read_limits)
            self.limits_pending = True
            pending.add_done_callback(self.finish_limits)
        if self.limits_pending:
            return Response(status_code=202, headers=NO_STORE)
        return JSONResponse(
            {
                "read_at": self.limits_read_at.isoformat() if self.limits_read_at else None,
                "subscriptions": [item.model_dump(mode="json") for item in self.subscriptions] if self.subscriptions is not None else None,
                "failed": self.limits_failed,
            },
            headers=NO_STORE | {"X-Content-Type-Options": "nosniff"},
        )

    def read_limits(self) -> list[BrowserSubscription]:
        reading = LimitsReport(self.stores.home).read()
        return browser_limits(reading.data, datetime.now(UTC))

    def finish_limits(self, pending: asyncio.Future[list[BrowserSubscription]]) -> None:
        try:
            self.subscriptions = pending.result()
        except Exception:
            self.limits_failed = True
        else:
            self.limits_read_at = datetime.now(UTC)
            self.limits_failed = False
        self.limits_expires = self.clock() + LIMITS_TTL
        self.limits_pending = False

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
        policy = f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        return HTMLResponse(PAGE.replace("{nonce}", nonce), headers=NO_STORE | {"Content-Security-Policy": policy, "Referrer-Policy": "no-referrer"})

    async def view(self, request: Request) -> Response:
        if self.pending is not None and not self.pending.done():
            # The tab tries on its next tick. No second read waits in the worker.
            return Response(status_code=202, headers=NO_STORE)
        started = self.clock()
        self.pending = asyncio.get_running_loop().run_in_executor(self.worker, self.render, request.query_params.get("project"))
        response = await asyncio.shield(self.pending)
        response.headers["Dashboard-Read-Ms"] = str(round((self.clock() - started) * 1000))
        return response

    def render(self, project_id: str | None) -> Response:
        report = DashboardReport(self.stores, self.letters)
        try:
            reading = report.read(project_id=project_id)
        except ReportError:
            return Response(status_code=500, headers=NO_STORE)
        if project_id is not None and not any(project.id == project_id for project in reading.data.projects):
            return Response(status_code=404, headers=NO_STORE)
        data = reading.data.model_dump(mode="json", by_alias=True, exclude={"project": {"letters"}})
        answer = Answer(ok=True, data=data, warnings=reading.warnings)
        display = {"known": reading.data.known, "work": browser_work(reading.data)}
        return JSONResponse({**answer.model_dump(), "display": display}, headers=NO_STORE | {"X-Content-Type-Options": "nosniff"})
