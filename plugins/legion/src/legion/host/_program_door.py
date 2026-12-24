import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from functools import partial
from typing import Protocol
from weakref import WeakValueDictionary

from fastapi import FastAPI, Request
from starlette.responses import Response, StreamingResponse

from legion.host._post_file import PostFile
from legion.host._post_form import PostForm
from legion.host._post_metadata import read_post_data
from legion.host._post_zip import PostZip
from legion.host._program_data import ProgramMessage
from legion.services.post import (
    OutsideMessage,
    OutsideReceipt,
    Post,
    PostError,
    Result,
    Submission,
    Upload,
)
from legion.services.post._outgoing import PackedPart
from legion.services.post._program_keys import ProgramGrant


class Work(Protocol):
    async def __call__[T](self, operation: Callable[[], T]) -> T: ...


class ProgramDoor:
    def __init__(self, post: Callable[[], Post], work: Work) -> None:
        self.post = post
        self.work = work
        self.loop: asyncio.AbstractEventLoop | None = None
        self.changed: WeakValueDictionary[str, asyncio.Event] = WeakValueDictionary()
        self.stopping = False
        self.calls: dict[asyncio.Task[None], ProgramGrant] = {}

    def mount(self, app: FastAPI) -> None:
        entries = "/channel/entries"
        entry = f"{entries}/{{entry}}"
        app.add_api_route("/channel", self.state, methods=["GET"])
        app.add_api_route("/channel/letters", self.bring, methods=["POST"])
        app.add_api_route(entries, self.ready, methods=["GET"])
        app.add_api_route(entry, self.fetch, methods=["GET"])
        app.add_api_route(f"{entry}/files/{{part}}", self.file, methods=["GET"])
        app.add_api_route(f"{entry}/files", self.zip, methods=["GET"])
        app.add_api_route(f"{entry}/result", self.result, methods=["POST"])
        app.add_api_route("/channel/events", self.events, methods=["GET"])

    def start(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.stopping = False
        with suppress(PostError):
            self.post().catalog.on_ready = self.signal

    def stop(self) -> None:
        self.stopping = True
        for event in list(self.changed.values()):
            event.set()

    def signal(self, channel: str) -> None:
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self.pulse, channel)

    def pulse(self, channel: str) -> None:
        event = self.changed.pop(channel, None)
        if event is not None:
            event.set()

    def revoke(self, channel: str, *, grant: ProgramGrant | None = None) -> None:
        for task, active in self.calls.items():
            if active.channel == channel and (grant is None or active == grant) and not task.cancelling():
                task.cancel()

    @staticmethod
    def grant(request: Request) -> ProgramGrant:
        return request.state.program

    async def state(self, request: Request) -> dict[str, object]:
        channel = self.grant(request).channel

        def wanted() -> dict[str, object]:
            catalog = self.post().catalog
            config = catalog.configuration(channel)
            return {
                "id": config.id,
                "mode": config.mode,
                "capabilities": config.capabilities,
                "topics": [{"id": topic.id, "name": topic.name} for topic in catalog.saved_topics(channel)],
            }

        return await self.work(wanted)

    async def bring(self, request: Request) -> OutsideReceipt:
        grant = self.grant(request)
        post = self.post()
        receipt: Submission[OutsideReceipt] | None = None

        @contextmanager
        def begin(data: ProgramMessage) -> Iterator[Upload]:
            nonlocal receipt
            message = OutsideMessage.model_validate(data.model_dump(exclude={"manifest"}))
            with post.channel.bring(grant.channel, message, data.manifest, grant=grant) as receipt:
                yield receipt.upload

        form = PostForm(request, ProgramMessage, begin)
        await form.parse(self.work, partial(post.keys.verify, grant))
        assert receipt is not None
        assert receipt.receipt is not None
        return receipt.receipt

    async def ready(self, request: Request) -> list[dict[str, object]]:
        entries = await self.work(partial(self.post().outgoing.ready, self.grant(request).channel))
        return [item.model_dump(exclude={"result", "failure", "sender_session"}, exclude_none=True) for item in entries]

    async def fetch(self, request: Request, entry: str) -> dict[str, object]:
        channel = self.grant(request).channel
        outgoing = self.post().outgoing

        def data() -> dict[str, object]:
            item = outgoing.entry(channel, entry)
            if item is None:
                raise PostError("Choose an entry offered to this channel", code="forbidden")
            view = item.model_dump(exclude={"command", "result", "failure", "sender_session"}, exclude_none=True)
            if item.command is not None:
                view.update(item.command.model_dump(exclude={"kind", "topic"}, exclude_none=True), command=item.command.kind)
            if item.kind == "message":
                manifest = outgoing.manifest(channel, entry)
                view.update(
                    text=manifest.text,
                    files=[{"id": part.part_id, "name": part.display_name, "type": part.type, "size": part.size, **({"voice": True} if part.voice else {})} for part in manifest.parts],
                )
            return view

        return await self.work(data)

    async def file(self, request: Request, entry: str, part: str) -> PostFile:
        with ExitStack() as resources:

            def open_file() -> PostFile:
                try:
                    attachment = self.post().outgoing.attachment(self.grant(request).channel, entry, part)
                except PostError as error:
                    if error.code == "missing":
                        raise PostError("Choose a file offered to this channel", code="forbidden") from None
                    raise
                resources.callback(attachment.stream.close)
                return PostFile(attachment, request.headers.getlist("range"), use_part_type=True)

            response = await self.work(open_file)
            resources.pop_all()
            return response

    async def zip(self, request: Request, entry: str) -> StreamingResponse:
        outgoing = self.post().outgoing
        channel = self.grant(request).channel
        try:
            pack = await self.work(partial(outgoing.pack, channel, entry))
        except PostError as error:
            if error.code == "missing":
                raise PostError("Choose files offered to this channel", code="forbidden") from None
            raise
        selected = set(request.query_params.getlist("file"))
        if selected.difference(part.part_id for part in pack.manifest.parts):
            raise PostError("Choose files offered to this channel", code="forbidden")
        parts = [PackedPart(index, part) for index, part in enumerate(pack.manifest.parts) if not selected or part.part_id in selected]
        return PostZip(parts, pack.open_part, self.work)

    async def result(self, request: Request, entry: str) -> Response:
        grant = self.grant(request)
        result = await read_post_data(request, Result)
        await self.work(partial(self.post().outgoing.record, grant.channel, entry, result, grant=grant))
        self.pulse(grant.channel)
        return Response(status_code=204)

    async def events(self, request: Request) -> StreamingResponse:
        channel = self.grant(request).channel

        async def stream() -> AsyncIterator[str]:
            seen: set[str] = set()
            while not self.stopping:
                change = self.changed.setdefault(channel, asyncio.Event())
                entries = await self.work(partial(self.post().outgoing.ready, channel))
                for item in entries:
                    if item.id not in seen:
                        yield f"data: {json.dumps(item.id)}\n\n"
                seen = {item.id for item in entries}
                await change.wait()

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


def log_refusal(status: int) -> None:
    if 400 <= status < 500:
        logging.getLogger("legion.post").info("Program call refused (%d)", status)
