import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass
from functools import partial

from fastapi import FastAPI, Request
from starlette.responses import JSONResponse, Response

from legion.host._post_metadata import read_post_data
from legion.host._program_data import NewProgram, TestMessage
from legion.host._program_door import ProgramDoor
from legion.host._skill_channels import SkillChannels
from legion.services.post.channels import (
    ChannelChange,
    ChannelHealth,
    ChannelOverview,
    Channels,
    Ends,
    History,
    IssuedKey,
    KeyRefusedError,
    OrderConsent,
    OrderRights,
    ProgramKeys,
    Queue,
    SafeLockedError,
    SafeMissingError,
    TopicChange,
    Topics,
    channel_health,
)
from legion.services.post.letters import PostError


@dataclass(eq=False)
class ChannelDoor:
    channels: Channels
    topics: Topics
    keys: ProgramKeys
    queue: Queue
    history: History
    orders: OrderRights
    door: ProgramDoor
    address: str
    skills: SkillChannels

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

    def health(self) -> list[ChannelHealth]:
        return [
            channel_health(config, "connected" if config.binding else self.keys.status(config.id).state, self.skills.state(config.id) if config.binding else "")
            for config in self.channels.channel_list()
        ]

    def overviews(self) -> list[ChannelOverview]:
        channels = []
        # The topics first: a yes to a channel that changes in between then names an old revision.
        topics = {config.id: self.topics.topic_statuses(config.id) for config in self.channels.channel_list()}
        for saved in self.channels.channel_list():
            config = saved
            pending = self.queue.pending(config.id)
            history = self.history.settled(config.id)
            key = self.keys.status(config.id)
            detail = self.skills.state(config.id) if config.binding else ""
            if (binding := config.binding) and binding.hidden_fields is None:
                with suppress(KeyRefusedError, SafeLockedError, SafeMissingError):
                    fields = frozenset(self.skills.storage.read(binding.reference))
                    config = config.model_copy(update={"binding": binding.model_copy(update={"hidden_fields": fields})})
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
        key = await self.door.work(partial(self.keys.create, data.name, data.mode, data.capabilities))
        return self.access(key, 201)

    async def wait_for_commands(self, request: Request, channel: str, commands: list[str]) -> None:
        if not commands or request.headers.get("Prefer") != "wait=2":
            return
        with suppress(TimeoutError, PostError):
            async with asyncio.timeout(2):
                while not self.door.notifications.stopping:
                    change = self.door.notifications.change(channel)
                    if not await self.door.work(partial(self.queue.commands_waiting, commands)):
                        return
                    await change.wait()

    async def change(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, ChannelChange)
        commands = await self.door.work(partial(self.channels.change_channel, channel, data))
        await self.wait_for_commands(request, channel, commands)
        logging.getLogger("legion.post").info("Channel settings saved")
        return Response(status_code=204)

    async def rotate(self, channel: str) -> JSONResponse:
        loop = asyncio.get_running_loop()

        def change_key() -> IssuedKey:
            issued = self.keys.issue(channel)
            if issued.revoked is not None:
                loop.call_soon_threadsafe(partial(self.door.revoke, channel, grant=issued.revoked))
            return issued

        return self.access(await self.door.work(change_key), 200)

    def access(self, key: IssuedKey, status: int) -> JSONResponse:
        body = {"id": key.id, "address": self.address, "key": key.value, "issued": key.issued}
        return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})

    async def remove(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, Ends)
        binding = await self.door.work(partial(self.channels.remove_channel, channel, data.ends))
        self.door.revoke(channel)
        warning = await self.skills.remove(channel, binding) if binding else None
        logging.getLogger("legion.post").info("Channel removed")
        if warning:
            return JSONResponse({"warning": warning})
        return Response(status_code=204)

    async def change_topic(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, TopicChange)
        command = await self.door.work(partial(self.topics.change_topic, channel, request.query_params.get("id"), data))
        await self.wait_for_commands(request, channel, [command] if command else [])
        logging.getLogger("legion.post").info("Channel topics saved")
        return Response(status_code=204)

    async def remove_topic(self, request: Request, channel: str) -> Response:
        topic = request.query_params.get("id")
        if not topic:
            raise PostError("Choose a topic to delete")
        command = await self.door.work(partial(self.topics.remove_topic, channel, topic))
        await self.wait_for_commands(request, channel, [command] if command else [])
        logging.getLogger("legion.post").info("Channel topics saved")
        return Response(status_code=204)

    async def allow_orders(self, request: Request, channel: str) -> Response:
        consent = await read_post_data(request, OrderConsent)
        await self.door.work(partial(self.orders.allow, channel, request.query_params.get("id"), consent.revision))
        logging.getLogger("legion.post").info("Orders allowed")
        return Response(status_code=204)

    async def withdraw_orders(self, request: Request, channel: str) -> Response:
        await self.door.work(partial(self.orders.withdraw, channel, request.query_params.get("id")))
        logging.getLogger("legion.post").info("Orders switched off")
        return Response(status_code=204)

    async def resend(self, request: Request, channel: str, entry: str) -> Response:
        command = await self.door.work(partial(self.history.resend, channel, entry))
        await self.wait_for_commands(request, channel, [command] if command else [])
        return Response(status_code=204)

    async def test(self, request: Request, channel: str) -> Response:
        data = await read_post_data(request, TestMessage)
        await self.door.work(partial(self.queue.send_test, channel, data.topic, data.mode))
        return Response(status_code=204)
