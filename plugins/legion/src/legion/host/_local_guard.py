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

from legion.host._post_refusal import post_refusal
from legion.host._dashboard_door import (
    BOX_ROUTE,
    NO_STORE,
    PIN_ROUTE,
    VIEW_ROUTES,
)
from legion.host._program_door import ProgramDoor, log_refusal
from legion.host._service_state import ServiceState
from legion.services.post.letters import PostError


class LocalGuard:
    def __init__(self, app: ASGIApp, state: ServiceState, programs: ProgramDoor | None, view_key: str) -> None:
        self.app = app
        self.state = state
        self.programs = programs
        self.view_authorization = f"Bearer {view_key}".encode("ascii")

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
        if headers.getlist("origin") != origins or headers.getlist("host") != [self.state.address]:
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
