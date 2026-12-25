import asyncio
import logging
from collections.abc import Callable
from functools import partial

from fastapi import FastAPI, Request
from starlette.responses import JSONResponse, Response

from legion.host._skill_channels import SkillChannels
from legion.services.post._skill_calls import problem
from legion.services.post._safe import SafeLockedError, SafeMissingError
from legion.host._post_metadata import read_post_data
from legion.host._program_data import NewProgram, TestMessage
from legion.host._program_door import ProgramDoor
from legion.services.post import (
    Channel,
    ChannelChange,
    ChannelOverview,
    Ends,
    IssuedKey,
    OrderConsent,
    Post,
    PostError,
    TopicChange,
)


class ProgramOwner:
    def __init__(self, post: Callable[[], Post], door: ProgramDoor, address: str, skills: SkillChannels) -> None:
        self.skills = skills
        self.post = post
        self.door = door
        self.address = address

    def mount(self, app: FastAPI) -> None:
        base = "/post/owner/channels"
        channel = f"{base}/{{channel}}"
        app.add_api_route(base, self.list_channels, methods=["GET"])
        app.add_api_route(base, self.add, methods=["POST"])
        app.add_api_route(channel, self.change, methods=["PATCH"])
        app.add_api_route(channel, self.remove, methods=["DELETE"])
        app.add_api_route(f"{channel}/key", self.rotate, methods=["POST"])
        app.add_api_route(f"{channel}/topics", self.change_topic, methods=["PATCH"])
        app.add_api_route(f"{channel}/topics", self.remove_topic, methods=["DELETE"])
        app.add_api_route(f"{channel}/orders", self.allow_orders, methods=["PUT"])
        app.add_api_route(f"{channel}/orders", self.withdraw_orders, methods=["DELETE"])
        app.add_api_route(f"{channel}/entries/{{entry}}/resend", self.resend, methods=["POST"])
        app.add_api_route(f"{channel}/test", self.test, methods=["POST"])

    async def list_channels(self) -> list[ChannelOverview]:
        return await self.door.work(self.overviews)

    def overviews(self) -> list[ChannelOverview]:
        post = self.post()
        channels = []
        # The topics first: a yes to a channel that changes in between then names an old revision.
        topics = {config.id: post.catalog.topic_statuses(config.id) for config in post.catalog.channel_list()}
        for config in post.catalog.channel_list():
            pending = post.outgoing.pending(config.id)
            history = post.outgoing.history(config.id)
            key = post.keys.status(config.id)
            detail = self.skills.state(config.id) if config.binding else ""
            channels.append(
                ChannelOverview(
                    channel=config,
                    detail=detail,
                    state=("waiting" if detail else "connected") if config.binding else key.state,
                    key_issued=key.issued,
                    topics=topics.get(config.id, []),
                    waiting=[item for item in pending if item.kind == "message"],
                    failed=[item for item in history if item.result and item.result.status == "failed"],
                    unconfirmed=[item for item in history if item.result and item.result.status == "unconfirmed"],
                    commands=[item for item in pending if item.kind == "command"],
                )
            )
        return channels

    async def add(self, request: Request) -> JSONResponse:
        data = await read_post_data(request, NewProgram)
        config = Channel(id=data.id, name=data.name if data.name is not None else data.id, mode=data.mode, capabilities=data.capabilities, own_program=True)
        key = await self.door.work(partial(self.post().keys.issue, config.id, create=config))
        return self.access(config.id, key, 201)

    async def change(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, ChannelChange)
        await self.door.work(partial(self.post().catalog.change_channel, channel, data))
        logging.getLogger("legion.post").info("Channel settings saved")
        return Response(status_code=204)

    async def rotate(self, channel: str) -> JSONResponse:
        loop = asyncio.get_running_loop()

        def change_key() -> IssuedKey:
            issued = self.post().keys.issue(channel)
            if issued.revoked is not None:
                loop.call_soon_threadsafe(partial(self.door.revoke, channel, grant=issued.revoked))
            return issued

        return self.access(channel, await self.door.work(change_key), 200)

    def access(self, channel: str, key: IssuedKey, status: int) -> JSONResponse:
        body = {"id": channel, "address": self.address, "key": key.value, "issued": key.issued}
        return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})

    async def remove(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, Ends)
        loop = asyncio.get_running_loop()

        def remove_channel() -> None:
            try:
                self.post().catalog.remove_channel(channel, data.ends, safe=self.skills.safe)
            except (SafeLockedError, SafeMissingError) as error:
                raise PostError(problem(error)) from None
            loop.call_soon_threadsafe(self.door.revoke, channel)
            logging.getLogger("legion.post").info("Channel removed")

        await self.door.work(remove_channel)
        await self.skills.remove(channel)
        return Response(status_code=204)

    async def change_topic(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, TopicChange)
        await self.door.work(partial(self.post().catalog.change_topic, channel, request.query_params.get("id"), data))
        logging.getLogger("legion.post").info("Channel topics saved")
        return Response(status_code=204)

    async def remove_topic(self, request: Request, channel: str) -> Response:
        topic = request.query_params.get("id")
        if not topic:
            raise PostError("Choose a topic to delete")
        await self.door.work(partial(self.post().catalog.remove_topic, channel, topic))
        logging.getLogger("legion.post").info("Channel topics saved")
        return Response(status_code=204)

    async def allow_orders(self, request: Request, channel: str) -> Response:
        consent = await read_post_data(request, OrderConsent)
        await self.door.work(partial(self.post().orders.allow, channel, request.query_params.get("id"), consent.revision))
        logging.getLogger("legion.post").info("Orders allowed")
        return Response(status_code=204)

    async def withdraw_orders(self, request: Request, channel: str) -> Response:
        await self.door.work(partial(self.post().orders.withdraw, channel, request.query_params.get("id")))
        logging.getLogger("legion.post").info("Orders switched off")
        return Response(status_code=204)

    async def resend(self, channel: str, entry: str) -> Response:
        await self.door.work(partial(self.post().outgoing.resend, channel, entry))
        return Response(status_code=204)

    async def test(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, TestMessage)
        await self.door.work(partial(self.post().outgoing.send_test, channel, data.topic, data.mode))
        return Response(status_code=204)
