import asyncio
from functools import partial
from secrets import compare_digest

from starlette.datastructures import Headers
from starlette.responses import JSONResponse, Response
from starlette.types import (
    ASGIApp,
    Message,
    Receive,
    Scope,
    Send,
)

from legion.host._program_door import ProgramDoor, log_refusal
from legion.host._service_state import ServiceState
from legion.services.post import PostError


class LocalGuard:
    def __init__(self, app: ASGIApp, state: ServiceState, programs: ProgramDoor) -> None:
        self.app = app
        self.state = state
        self.programs = programs

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        path = scope["path"]
        supplied = headers.getlist("authorization")
        program = path == "/channel" or path.startswith("/channel/")
        if "origin" in headers or headers.getlist("host") != [self.state.address]:
            if program:
                log_refusal(403)
            await Response(status_code=403)(scope, receive, send)
            return
        if not program:
            if len(supplied) != 1 or not compare_digest(supplied[0].encode("latin-1"), self.state.authorization.encode("ascii")):
                if any(value.startswith("Bearer ps-") for value in supplied):
                    log_refusal(403)
                await Response(status_code=403)(scope, receive, send)
                return
            owner_call = path == "/post/owner/inbox" or path == "/post/owner/channels" or path.startswith("/post/owner/channels/")
            if owner_call and "legion-call-id" in headers:
                log_refusal(403)
                await JSONResponse({"detail": "Use an owner call"}, status_code=403)(scope, receive, send)
                return
            await self.app(scope, receive, send)
            return

        await self.program_call(scope, receive, send, supplied)

    async def program_call(self, scope: Scope, receive: Receive, send: Send, supplied: list[str]) -> None:
        started = False
        events = False

        async def send_program(message: Message) -> None:
            nonlocal started, events
            if message["type"] == "http.response.start":
                log_refusal(message["status"])
                started = True
                events = Headers(raw=message.get("headers", [])).get("content-type", "").startswith("text/event-stream")
            await send(message)

        try:
            if len(supplied) != 1 or not supplied[0].startswith("Bearer ps-"):
                raise PostError("Use the current program key", code="unauthorized")
            keys = self.programs.post().keys
            grant = await self.programs.work(partial(keys.authenticate, supplied[0]))
            scope.setdefault("state", {})["program"] = grant

            async def call() -> None:
                await self.programs.work(partial(keys.verify, grant))
                if scope["path"].endswith("/"):
                    await Response(status_code=404)(scope, receive, send_program)
                    return
                await self.app(scope, receive, send_program)

            task = asyncio.create_task(call())
            self.programs.calls[task] = grant
            try:
                await task
            except asyncio.CancelledError:
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    raise
                if not started:
                    await JSONResponse({"detail": "Use the current program key"}, status_code=401)(scope, receive, send_program)
                elif events:
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
                else:
                    raise
            finally:
                self.programs.calls.pop(task, None)
        except PostError as error:
            if started:
                return
            status = 401 if error.code == "unauthorized" else 503
            await JSONResponse({"detail": str(error)}, status_code=status)(scope, receive, send_program)
