import asyncio
from functools import partial
from secrets import compare_digest

from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import (
    ASGIApp,
    Message,
    Receive,
    Scope,
    Send,
)

from legion.core._bearer_keys import parse_fingerprint
from legion.host._dashboard_door import (
    ANSWER_ROUTE,
    BOX_ROUTE,
    BROWSER_POSTS,
    DIAGRAM_ROUTE,
    KEY_ROUTE,
    NO_STORE,
    READ_ROUTES,
    VIEW_ROUTES,
    DashboardDoor,
)
from legion.host._post_refusal import post_refusal, refusal
from legion.host._program_door import ProgramDoor, log_refusal
from legion.host._service_state import ServiceState
from legion.services.dashboard._tokens import TokenGrant
from legion.services.post.letters import PostError


def _refused(headers: dict[str, str] | None = None) -> Response:
    return refusal(403, "forbidden", "This call is not accepted from here or with this key.", headers)


class LocalGuard:
    def __init__(self, app: ASGIApp, state: ServiceState, programs: ProgramDoor | None, dashboard: DashboardDoor) -> None:
        self.app = app
        self.state = state
        self.programs = programs
        self.dashboard = dashboard
        self.view_authorization = f"Bearer {dashboard.key}".encode("ascii")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path = scope["path"]
        supplied = headers.getlist("authorization")
        program = path == "/channel" or path.startswith("/channel/")
        dashboard = path in VIEW_ROUTES or path in {"/dashboard", "/dashboard/code", KEY_ROUTE, BOX_ROUTE}
        # The described addresses refuse in the one error form. The owner's own stay bare, which Legion's commands expect.
        denied = _refused(NO_STORE) if dashboard else _refused() if program else Response(status_code=403)
        origins = [f"http://{self.state.address}"] if path in BROWSER_POSTS and scope["method"] == "POST" else []
        hosts = headers.getlist("host")
        supplied_origins = headers.getlist("origin")
        if hosts != [self.state.address] and len(hosts) == 1:
            outside_read = scope["method"] == "GET" and not supplied_origins
            outside_post = path in {ANSWER_ROUTE, DIAGRAM_ROUTE} and scope["method"] == "POST" and supplied_origins in ([f"https://{hosts[0]}"], [f"http://{hosts[0]}"])
            if outside_read and (path == "/dashboard" or (path == BOX_ROUTE and not supplied)):
                scope.setdefault("state", {})["dashboard_outside"] = True
                await self.app(scope, receive, send)
                return
            if (outside_read and path in READ_ROUTES) or outside_post:
                await self.token_call(scope, receive, send, supplied)
                return
        if supplied_origins != origins or hosts != [self.state.address]:
            if program:
                log_refusal(403)
            await denied(scope, receive, send)
            return
        if not program:
            if path == BOX_ROUTE:
                if scope["method"] == "GET" and not supplied:
                    await self.app(scope, receive, send)
                else:
                    await denied(scope, receive, send)
                return
            shell = path == "/dashboard" and not supplied
            exchange = path == KEY_ROUTE and len(supplied) == 1 and supplied[0].startswith("Bearer dc-")
            if (scope["method"] == "GET" and shell) or (scope["method"] == "POST" and exchange):
                await self.app(scope, receive, send)
                return
            expected = self.view_authorization if path in VIEW_ROUTES else self.state.authorization.encode("ascii")
            if len(supplied) != 1 or not compare_digest(supplied[0].encode("latin-1"), expected):
                if any(value.startswith("Bearer ps-") for value in supplied):
                    log_refusal(403)
                await denied(scope, receive, send)
                return
            owner_call = path == "/post/owner/inbox" or path == "/post/owner/channels" or path.startswith("/post/owner/channels/")
            if owner_call and "legion-call-id" in headers:
                log_refusal(403)
                await post_refusal(PostError("Use an owner call", code="forbidden"))(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return

        if self.programs is None:
            await self.app(scope, receive, send)
        else:
            await self.program_call(self.programs, scope, receive, send, supplied)

    async def check_token(self, text: str) -> TokenGrant | Response:
        return await asyncio.get_running_loop().run_in_executor(self.dashboard.token_worker, self.dashboard.check_token, text)

    async def token_call(self, scope: Scope, receive: Receive, send: Send, supplied: list[str]) -> None:
        text = supplied[0].removeprefix("Bearer ") if len(supplied) == 1 and supplied[0].startswith("Bearer ") else ""
        revision = parse_fingerprint(text, "lg-")
        if revision is None:
            await refusal(401, "unauthorized", "Use a dashboard token that is still valid.", NO_STORE)(scope, receive, send)
            return
        grant = await self.check_token(text)
        if isinstance(grant, Response):
            await grant(scope, receive, send)
            return

        scope.setdefault("state", {}).update(dashboard_outside=True, dashboard_token=grant, dashboard_revision=revision)
        if scope["path"] == ANSWER_ROUTE:
            if grant.right != "read and answer":
                await refusal(403, "forbidden", "This token can only read.", NO_STORE)(scope, receive, send)
            else:
                await self.app(scope, receive, send)
            return
        allowed = True

        async def send_checked(message: Message) -> None:
            nonlocal allowed
            if message["type"] == "http.response.start":
                checked = await self.check_token(text)
                if isinstance(checked, Response):
                    allowed = False
                    await checked(scope, receive, send)
            if allowed:
                await send(message)

        await self.app(scope, receive, send_checked)

    async def program_call(self, programs: ProgramDoor, scope: Scope, receive: Receive, send: Send, supplied: list[str]) -> None:
        started = False

        async def send_program(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                log_refusal(message["status"])
                started = True
            await send(message)

        try:
            if len(supplied) != 1 or not supplied[0].startswith("Bearer ps-"):
                raise PostError("Use the current program key", code="unauthorized")
            keys = programs.keys
            grant = await programs.work(partial(keys.authenticate, supplied[0]))
            scope.setdefault("state", {})["program"] = grant

            async def call() -> None:
                await programs.work(partial(keys.verify, grant))
                if scope["path"].endswith("/"):
                    await Response(status_code=404)(scope, receive, send_program)
                    return
                await self.app(scope, receive, send_program)

            task = asyncio.create_task(call())
            programs.calls[task] = grant
            try:
                await task
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise
                if not started:
                    await post_refusal(PostError("Use the current program key", code="unauthorized"))(scope, receive, send_program)
                elif scope["path"] == "/channel/events":
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                else:
                    raise
            finally:
                programs.calls.pop(task, None)
        except PostError as error:
            if started:
                return
            await post_refusal(error)(scope, receive, send_program)
