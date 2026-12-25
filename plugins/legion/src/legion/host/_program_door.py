import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import ExitStack, contextmanager
from functools import partial
from typing import Protocol

from fastapi import FastAPI, Request
from starlette.responses import Response, StreamingResponse

from legion.host._menu_replies import MenuQuestion, MenuReplies
from legion.host._post_file import PostFile
from legion.host._post_form import PostForm
from legion.host._post_metadata import read_post_data
from legion.host._post_zip import PostZip
from legion.host._program_data import ProgramMessage
from legion.host._program_events import ProgramEvents
from legion.services.post import (
    Entry,
    OutsideMessage,
    OutsideReceipt,
    Post,
    PostError,
    Result,
    Submission,
    Upload,
)
from legion.services.post._program_keys import ProgramGrant


class Work(Protocol):
    async def __call__[T](self, operation: Callable[[], T]) -> T: ...


class ProgramDoor:
    def __init__(self, post: Callable[[], Post], work: Work, notifications: ProgramEvents, replies: MenuReplies) -> None:
        self.post = post
        self.work = work
        self.notifications = notifications
        self.replies = replies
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
            menu = {"menu": config.shown_menu} if config.has_menu else {}
            return {
                **menu,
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
        topic: str | None = None

        @contextmanager
        def begin(data: ProgramMessage) -> Iterator[Upload]:
            nonlocal receipt, topic
            topic = data.topic
            message = OutsideMessage.model_validate(data.model_dump(exclude={"manifest"}))
            with post.channel.bring(grant.channel, message, data.manifest, grant=grant) as receipt:
                yield receipt.upload

        form = PostForm(request, ProgramMessage, begin)
        await form.parse(self.work, partial(post.keys.verify, grant))
        assert receipt is not None
        assert receipt.receipt is not None
        if receipt.receipt.action is not None:
            self.replies.ask(MenuQuestion(grant.channel, topic, receipt.receipt.epoch, receipt.receipt.action))
        return receipt.receipt

    async def ready(self, request: Request) -> list[dict[str, object]]:
        entries = await self.work(partial(self.post().outgoing.ready, self.grant(request).channel))
        return [entry_view(item) for item in entries]

    async def fetch(self, request: Request, entry: str) -> dict[str, object]:
        channel = self.grant(request).channel
        outgoing = self.post().outgoing

        def data() -> dict[str, object]:
            item = outgoing.entry(channel, entry, required=True)
            assert item is not None
            view = entry_view(item)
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
                attachment = self.post().outgoing.attachment(self.grant(request).channel, entry, part)
                resources.callback(attachment.stream.close)
                return PostFile(attachment, request.headers.getlist("range"), use_part_type=True)

            response = await self.work(open_file)
            resources.pop_all()
            return response

    async def zip(self, request: Request, entry: str) -> StreamingResponse:
        outgoing = self.post().outgoing
        channel = self.grant(request).channel
        pack = await self.work(partial(outgoing.pack, channel, entry))
        selected = set(request.query_params.getlist("file"))
        if selected.difference(part.part_id for part in pack.manifest.parts):
            raise PostError("Choose files offered to this channel", code="forbidden")
        parts = {index: part for index, part in enumerate(pack.manifest.parts) if not selected or part.part_id in selected}
        return PostZip(parts, pack.open_part, self.work)

    async def result(self, request: Request, entry: str) -> Response:
        grant = self.grant(request)
        result = await read_post_data(request, Result)
        await self.work(partial(self.post().outgoing.record, grant.channel, entry, result, grant=grant))
        return Response(status_code=204)

    async def events(self, request: Request) -> StreamingResponse:
        channel = self.grant(request).channel

        async def stream() -> AsyncIterator[str]:
            seen: set[str] = set()
            while not self.notifications.stopping:
                change = self.notifications.change(channel)
                entries = await self.work(partial(self.post().outgoing.ready, channel))
                for item in entries:
                    if item.id not in seen:
                        yield f"data: {json.dumps(item.id)}\n\n"
                seen = {item.id for item in entries}
                await change.wait()

        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


def entry_view(item: Entry) -> dict[str, object]:
    view = item.model_dump(exclude={"command", "result", "failure", "sender_session", "at"}, exclude_none=True)
    if item.command is not None:
        view.update(item.command.model_dump(exclude={"kind", "topic"}, exclude_none=True), command=item.command.kind)
    return view


def log_refusal(status: int) -> None:
    if 400 <= status < 500:
        logging.getLogger("legion.post").info("Program call refused (%d)", status)
