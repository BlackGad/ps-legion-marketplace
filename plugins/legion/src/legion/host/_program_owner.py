import asyncio
import logging
from collections.abc import Callable
from functools import partial

from fastapi import FastAPI, Request
from starlette.responses import JSONResponse, Response

from legion.host._post_metadata import read_post_data
from legion.host._program_data import NewProgram, ProgramSettings, TestMessage
from legion.host._program_door import ProgramDoor
from legion.services.post import (
    Channel,
    ChannelOverview,
    Post,
    PostError,
    Topic,
)


class ProgramOwner:
    def __init__(self, post: Callable[[], Post], door: ProgramDoor, address: str) -> None:
        self.post = post
        self.door = door
        self.address = address

    def mount(self, app: FastAPI) -> None:
        base = "/post/owner/channels"
        channel = f"{base}/{{channel}}"
        app.add_api_route(base, self.list_channels, methods=["GET"])
        app.add_api_route(base, self.add, methods=["POST"])
        app.add_api_route(channel, self.change, methods=["PUT"])
        app.add_api_route(channel, self.remove, methods=["DELETE"])
        app.add_api_route(f"{channel}/key", self.rotate, methods=["POST"])
        app.add_api_route(f"{channel}/topics", self.save_topic, methods=["PUT", "DELETE"])
        app.add_api_route(f"{channel}/entries/{{entry}}/resend", self.resend, methods=["POST"])
        app.add_api_route(f"{channel}/test", self.test, methods=["POST"])

    async def list_channels(self) -> list[ChannelOverview]:
        return await self.door.work(self.overviews)

    def overviews(self) -> list[ChannelOverview]:
        post = self.post()
        channels = []
        for config in post.catalog.channel_list():
            pending = post.outgoing.pending(config.id)
            history = post.outgoing.history(config.id)
            channels.append(
                ChannelOverview(
                    channel=config,
                    state=post.keys.state(config.id),
                    topics=post.catalog.topic_statuses(config.id),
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
        return JSONResponse({"id": config.id, "address": self.address, "key": key.value}, status_code=201, headers={"Cache-Control": "no-store"})

    async def change(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, ProgramSettings)

        def save() -> None:
            catalog = self.post().catalog
            previous = catalog.configuration(channel)
            if data.mode is None and data.capabilities is not None and previous.mode not in data.capabilities.modes:
                raise PostError("Send the new mode with these capabilities")
            config = previous.model_copy(update={name: value for name, value in data if value is not None})
            catalog.save_channel(config)

        await self.door.work(save)
        logging.getLogger("legion.post").info("Channel settings saved")
        return Response(status_code=204)

    async def rotate(self, channel: str) -> JSONResponse:
        loop = asyncio.get_running_loop()

        def change_key() -> str:
            issued = self.post().keys.issue(channel)
            if issued.revoked is not None:
                loop.call_soon_threadsafe(partial(self.door.revoke, channel, grant=issued.revoked))
            return issued.value

        key = await self.door.work(change_key)
        return JSONResponse({"id": channel, "address": self.address, "key": key}, headers={"Cache-Control": "no-store"})

    async def remove(self, channel: str) -> Response:
        loop = asyncio.get_running_loop()

        def remove_channel() -> None:
            self.post().catalog.remove_channel(channel)
            loop.call_soon_threadsafe(self.door.revoke, channel)
            logging.getLogger("legion.post").info("Channel removed")

        await self.door.work(remove_channel)
        return Response(status_code=204)

    async def save_topic(self, request: Request, channel: str) -> Response:
        catalog = self.post().catalog
        if request.method == "DELETE":
            await self.door.work(partial(catalog.remove_topic, channel, request.query_params.get("id")))
        else:
            topic = await read_post_data(request, Topic)
            await self.door.work(partial(catalog.save_topic, channel, topic))
        logging.getLogger("legion.post").info("Channel topics saved")
        return Response(status_code=204)

    async def resend(self, channel: str, entry: str) -> Response:
        await self.door.work(partial(self.post().outgoing.resend, channel, entry))
        return Response(status_code=204)

    async def test(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, TestMessage)
        await self.door.work(partial(self.post().outgoing.send_test, channel, data.topics))
        return Response(status_code=204)
