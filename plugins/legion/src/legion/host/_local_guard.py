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

from legion.core._bearer_keys import fingerprint
from legion.host._dashboard_door import (
    BOX_ROUTE,
    NO_STORE,
    PIN_ROUTE,
    VIEW_ROUTES,
    DashboardDoor,
)
from legion.host._post_refusal import post_refusal
from legion.host._program_door import ProgramDoor, log_refusal
from legion.host._service_state import ServiceState
from legion.services.dashboard._tokens import TokenGrant, TokenRejectedError, TokenStoreError
from legion.services.post.letters import PostError

OUTSIDE_GET = {
    "/dashboard": "page",
    "/dashboard/view": "token",
    "/dashboard/limits": "token",
    "/dashboard/file": "token",
    BOX_ROUTE: "ticket",
}


class LocalGuard:
    def __init__(self, app: ASGIApp, state: ServiceState, programs: ProgramDoor | None, dashboard: DashboardDoor) -> None:
        self.app = app
        self.state = state
        self.programs = programs
        self.tokens = dashboard.tokens
        self.view_authorization = f"Bearer {dashboard.key}".encode("ascii")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path = scope["path"]
        supplied = headers.getlist("authorization")
        program = path == "/channel" or path.startswith("/channel/")
        dashboard = path in VIEW_ROUTES or path in {"/dashboard", "/dashboard/code", "/dashboard/key", BOX_ROUTE}
        response_headers = NO_STORE if dashboard else None
        origins = [f"http://{self.state.address}"] if path == PIN_ROUTE and scope["method"] == "POST" else []
        hosts = headers.getlist("host")
        if hosts != [self.state.address] and len(hosts) == 1 and not headers.getlist("origin") and scope["method"] == "GET":
            access = OUTSIDE_GET.get(path)
            if access == "page" or (access == "ticket" and not supplied):
                scope.setdefault("state", {})["dashboard_host"] = hosts[0]
                await self.app(scope, receive, send)
                return
            if access == "token":
                await self.token_call(scope, receive, send, hosts[0], supplied)
                return
        if headers.getlist("origin") != origins or hosts != [self.state.address]:
            if program:
                log_refusal(403)
            await Response(status_code=403, headers=response_headers)(scope, receive, send)
            return
        if not program:
            if path == BOX_ROUTE:
                if scope["method"] == "GET" and not supplied:
                    await self.app(scope, receive, send)
                else:
                    await Response(status_code=403, headers=NO_STORE)(scope, receive, send)
                return
            shell = path == "/dashboard" and not supplied
            exchange = path == "/dashboard/key" and len(supplied) == 1 and supplied[0].startswith("Bearer dc-")
            if scope["method"] == "GET" and (shell or exchange):
                await self.app(scope, receive, send)
                return
            expected = self.view_authorization if path in VIEW_ROUTES else self.state.authorization.encode("ascii")
            if len(supplied) != 1 or not compare_digest(supplied[0].encode("latin-1"), expected):
                if any(value.startswith("Bearer ps-") for value in supplied):
                    log_refusal(403)
                await Response(status_code=403, headers=response_headers)(scope, receive, send)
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

    async def check_token(self, text: str) -> TokenGrant | None:
        try:
            return await asyncio.to_thread(self.tokens.check, text)
        except (TokenRejectedError, TokenStoreError):
            return None

    async def token_call(self, scope: Scope, receive: Receive, send: Send, host: str, supplied: list[str]) -> None:
        refused = Response(status_code=401, headers=NO_STORE)
        text = supplied[0][7:] if len(supplied) == 1 and supplied[0].startswith("Bearer lg-") else ""
        grant = await self.check_token(text) if text else None
        if grant is None:
            await refused(scope, receive, send)
            return

        scope.setdefault("state", {}).update(dashboard_host=host, dashboard_token=grant, dashboard_revision=fingerprint(text))
        allowed = True

        async def send_checked(message: Message) -> None:
            nonlocal allowed
            if message["type"] == "http.response.start":
                allowed = await self.check_token(text) is not None
                if not allowed:
                    await refused(scope, receive, send)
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
