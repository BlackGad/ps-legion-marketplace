import asyncio
from collections.abc import Callable
from concurrent.futures import Executor
from functools import partial
from secrets import token_hex

from fastapi import FastAPI, Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from legion.console import Renderer
from legion.host._dashboard_html import PAGE
from legion.reports._dashboard import DashboardGroup, DashboardReport
from legion.reports._report import ReportError
from legion.services.post.letters import InboxListing
from legion.services.stores import Stores

NO_STORE = {"Cache-Control": "no-store"}


class DashboardDoor:
    def __init__(self, stores: Stores, letters: Callable[[], InboxListing], worker: Executor) -> None:
        self.stores = stores
        self.letters = letters
        self.worker = worker
        self.key = f"dv-{token_hex(32)}"
        self.pending: asyncio.Future[Response] | None = None

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/dashboard", self.page, methods=["GET"], response_class=HTMLResponse)
        app.add_api_route("/dashboard/key", self.grant, methods=["GET"])
        app.add_api_route("/dashboard/view", self.view, methods=["GET"], response_class=HTMLResponse)

    async def grant(self) -> JSONResponse:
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
        self.pending = asyncio.get_running_loop().run_in_executor(self.worker, partial(self.render, by, query.get("project")))
        return await asyncio.shield(self.pending)

    def render(self, by: DashboardGroup, project_id: str | None) -> Response:
        report = DashboardReport(self.stores, self.letters, by=by)
        try:
            reading = report.read(project_id=project_id)
        except ReportError:
            return Response(status_code=500, headers=NO_STORE)
        if project_id is not None and reading.data.project is None:
            return Response(status_code=404, headers=NO_STORE)
        html = Renderer(color=True).html_fragment(report.view(reading, show_subject=False))
        return HTMLResponse(html, headers=NO_STORE | {"X-Content-Type-Options": "nosniff"})
