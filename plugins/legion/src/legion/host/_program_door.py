import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import partial

from fastapi import FastAPI, Request
from starlette.responses import Response, StreamingResponse

from legion.host._menu_replies import MenuQuestion, MenuReplies
from legion.host._post_file import PostFile, stream_file
from legion.host._post_form import PostForm
from legion.host._post_metadata import read_post_data
from legion.host._post_zip import PostZip
from legion.host._program_data import ProgramMessage
from legion.host._program_events import ProgramEvents
from legion.services.post.channels import (
    ChannelMailbox,
    Channels,
    Delivery,
    Entry,
    OutsideMessage,
    OutsideReceipt,
    ProgramGrant,
    ProgramKeys,
    Queue,
    Result,
    Topics,
)
from legion.services.post.letters import (
    PostError,
    Submission,
    Upload,
    Work,
)


@dataclass(eq=False)
class ProgramDoor:
    channels: Callable[[], Channels]
    topics: Callable[[], Topics]
    keys: Callable[[], ProgramKeys]
    channel: Callable[[], ChannelMailbox]
    queue: Callable[[], Queue]
    delivery: Callable[[], Delivery]
    work: Work
    notifications: ProgramEvents
    replies: MenuReplies
    calls: dict[asyncio.Task[None], ProgramGrant] = field(default_factory=dict, init=False)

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
            config = self.channels().configuration(channel)
            menu = {"menu": config.shown_menu} if config.has_menu else {}
            return {
                **menu,
                "id": config.id,
                "mode": config.mode,
                "capabilities": config.capabilities,
                "topics": [{"id": topic.id, "name": topic.name} for topic in self.topics().saved_topics(channel)],
            }

        return await self.work(wanted)

    async def bring(self, request: Request) -> OutsideReceipt:
        grant = self.grant(request)
        receipt: Submission[OutsideReceipt] | None = None
        topic: str | None = None

        @contextmanager
        def begin(data: ProgramMessage) -> Iterator[Upload]:
            nonlocal receipt, topic
            topic = data.topic
            message = OutsideMessage.model_validate(data.model_dump(exclude={"manifest"}, exclude_unset=True))
            with self.channel().bring(grant, message, data.manifest) as receipt:
                yield receipt.upload

        form = PostForm(request, ProgramMessage, begin)
        await form.parse(self.work, partial(self.keys().verify, grant))
        assert receipt is not None
        assert receipt.receipt is not None
        if receipt.receipt.action is not None:
            self.replies.ask(MenuQuestion(grant.channel, topic, receipt.receipt.epoch, receipt.receipt.action))
        return receipt.receipt

    async def ready(self, request: Request) -> list[dict[str, object]]:
        entries = await self.work(partial(self.queue().ready, self.grant(request).channel))
        return [entry_view(item) for item in entries]

    async def fetch(self, request: Request, entry: str) -> dict[str, object]:
        channel = self.grant(request).channel

        def data() -> dict[str, object]:
            item = self.queue().entry(channel, entry, required=True)
            assert item is not None
            view = entry_view(item)
            if item.kind == "message":
                manifest = self.delivery().manifest(channel, entry)
                view.update(
                    text=manifest.text,
                    files=[{"id": part.part_id, "name": part.display_name, "type": part.type, "size": part.size, **({"voice": True} if part.voice else {})} for part in manifest.parts],
                )
            return view

        return await self.work(data)

    async def file(self, request: Request, entry: str, part: str) -> PostFile:
        return await stream_file(request, self.work, lambda: self.delivery().attachment(self.grant(request).channel, entry, part), use_part_type=True)

    async def zip(self, request: Request, entry: str) -> StreamingResponse:
        channel = self.grant(request).channel
        pack = await self.work(partial(self.delivery().pack, channel, entry))
        selected = set(request.query_params.getlist("file"))
        if selected.difference(part.part_id for part in pack.manifest.parts):
            raise PostError("Choose files offered to this channel", code="forbidden")
        parts = {index: part for index, part in enumerate(pack.manifest.parts) if not selected or part.part_id in selected}
        return PostZip(parts, pack.open_part, self.work)

    async def result(self, request: Request, entry: str) -> Response:
        grant = self.grant(request)
        result = await read_post_data(request, Result)
        await self.work(partial(self.delivery().record, grant.channel, entry, result, grant=grant))
        return Response(status_code=204)

    async def events(self, request: Request) -> StreamingResponse:
        channel = self.grant(request).channel

        async def stream() -> AsyncIterator[str]:
            seen: set[str] = set()
            while not self.notifications.stopping:
                change = self.notifications.change(channel)
                entries = await self.work(partial(self.queue().ready, channel))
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
