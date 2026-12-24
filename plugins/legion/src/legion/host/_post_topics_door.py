import asyncio
import logging
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from functools import partial
from pathlib import Path

from fastapi import FastAPI, Request
from pydantic import TypeAdapter, ValidationError

from legion.host._post_door import PostDoor, read_metadata
from legion.host._post_form import PostForm
from legion.services.post import (
    Filters,
    Manifest,
    Message,
    PostError,
    SendReceipt,
    Submission,
    Upload,
)


class TopicSubmission(Message):
    manifest: Manifest


class PostTopicsDoor:
    def __init__(self, door: PostDoor) -> None:
        self.door = door

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/filters", self.filters, methods=["POST"])
        app.add_api_route("/post/messages", self.submit, methods=["POST"])

    @asynccontextmanager
    async def lifespan(self, _app: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(self.maintain())
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def maintain(self) -> None:
        while True:
            await asyncio.sleep(5)
            if self.door.available:
                try:
                    await self.door.work(self.door.require_post().maintain)
                except PostError:
                    logging.getLogger("legion.host").info("Post maintenance could not finish")

    async def filters(self, request: Request) -> Filters:
        launch = await self.door.work(partial(self.door.verify, request))
        body = await read_metadata(request)
        try:
            place = TypeAdapter(Path | None).validate_json(body)
        except (ValidationError, ValueError, RecursionError):
            raise PostError("Post needs a repository path or null") from None

        def read() -> Filters:
            self.door.recheck(launch)
            return self.door.require_post().topics.filters(self.door.reader(launch), place)

        return await self.door.work(read)

    async def submit(self, request: Request) -> SendReceipt:
        launch = await self.door.work(partial(self.door.verify, request))
        submitted: Submission[SendReceipt] | None = None

        @contextmanager
        def begin(body: TopicSubmission) -> Iterator[Upload]:
            nonlocal submitted
            with self.door.require_post().topics.send(self.door.reader(launch), body, body.manifest) as submitted:
                yield submitted.upload

        await PostForm(request, TopicSubmission, begin).parse(self.door.work, partial(self.door.recheck, launch))
        assert submitted is not None
        assert submitted.receipt is not None
        return submitted.receipt
