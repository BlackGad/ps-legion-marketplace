import asyncio
import ssl
import time
from collections.abc import Callable
from functools import partial
from importlib import import_module
from typing import Any

import httpx
import truststore

from .graph import Graph
from .message import NEW_POST


class KeyRefusedError(Exception):
    pass


class ChannelError(Exception):
    pass


def status(error: Exception) -> int | None:
    return getattr(error, "status_code", None) or getattr(getattr(error, "response", None), "status_code", None)


def retry_after(error: Exception) -> int | None:
    response = getattr(error, "response", None)
    delay = response.headers.get("Retry-After", "") if response is not None and status(error) == 429 else ""
    return int(delay) if delay.isdecimal() and len(delay) <= 9 else None


def detail(error: Exception) -> dict:
    if isinstance(error, KeyRefusedError):
        return {"code": "key", "detail": ""}
    if isinstance(error, ChannelError):
        return {"code": "channel", "detail": str(error)}
    if status(error) in (403, 404) or getattr(error, "terminal", False):
        return {"code": "channel", "detail": "Check that the bot has access to the team and Socket Mode."}
    return {"code": "connection", "detail": ""}


class Client:
    def __init__(self, keys: dict) -> None:
        apps = import_module("microsoft_teams.apps")
        self.models = import_module("microsoft_teams.api")
        cloud = self.models.config_from_cloud_name("Public")
        self.keys = keys
        self.http = httpx.AsyncClient(timeout=20, verify=truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
        self.tokens: dict[str, tuple[float, Any]] = {}
        self.graph = Graph(self.http, partial(self.token, cloud.graph_scope), self.call)
        bot_token = partial(self.token, cloud.bot_scope)
        options = import_module("microsoft_teams.common").ClientOptions(timeout=20, token=bot_token)
        self.api = self.models.ApiClient("https://smba.trafficmanager.net/teams", options)
        self.socket = apps.SocketModeAdapter(process_activity=self.receive, get_app_token=bot_token, client_id=keys["client_id"])
        self.socket.events.on("ready", self.connected)
        self.socket.events.on("disconnected", self.disconnected)
        self.ready = asyncio.Event()
        self.deadline: asyncio.TimerHandle | None = None
        self.lost = asyncio.Event()
        self.error: Exception = ConnectionError()
        self.serving: asyncio.Task[None] | None = None
        self.incoming: asyncio.Queue[tuple[dict, asyncio.Future[int]] | None] = asyncio.Queue()
        self.renewed = False
        self.reading = False
        self.posts: asyncio.Queue[dict] | None = None

    async def token(self, scope: str) -> Any:
        # The SDK's default credential provider performs blocking discovery during connect.
        until, value = self.tokens.get(scope, (0, ""))
        if until > time.time():
            return value
        try:
            url = f"https://login.microsoftonline.com/{self.keys['tenant_id']}/oauth2/v2.0/token"
            response = await self.http.post(url, data={"grant_type": "client_credentials", "client_id": self.keys["client_id"], "client_secret": self.keys["client_secret"], "scope": scope})
            data = response.raise_for_status().json()
            value = self.models.JsonWebToken(data["access_token"])
            self.tokens[scope] = (time.time() + int(data["expires_in"]) - 300, value)
            return value
        except Exception as error:
            if status(error) in (400, 401, 403):
                self.fail(KeyRefusedError())
                raise self.error from None
            if status(error) == 429:
                raise
            raise ConnectionRefusedError from None

    async def call(self, method: Callable, *args: Any, wait: int | None = None) -> Any:
        refreshed = False
        while True:
            try:
                return await method(*args)
            except Exception as error:
                if status(error) == 401:
                    self.tokens.clear()
                    if refreshed:
                        self.fail(error)
                        raise
                    refreshed = True
                elif wait is not None and (delay := retry_after(error)) is not None and delay <= wait:
                    await asyncio.sleep(delay)
                    wait = wait - delay if delay else None
                else:
                    raise

    async def check_team(self, team: str, writer: str, channel: str | None = None) -> str:
        general = await self.graph.primary(team)
        if channel is not None and channel != general:
            raise ChannelError(NEW_POST)
        await self.members(general, writer)
        return general

    async def members(self, general: str, writer: str) -> None:
        page = await self.call(self.api.conversations.get_paged_members, general)
        if page.continuation_token or [member.aad_object_id for member in page.members] != [writer]:
            raise ChannelError("Use a private team where you are the only member.")

    def connected(self, _event: Any) -> None:
        if self.socket.status == "ready":
            if self.deadline:
                self.deadline.cancel()
                self.deadline = None
            if self.ready.is_set() and not self.renewed:
                self.renewed = True
                self.incoming.put_nowait(None)
            self.ready.set()

    def disconnected(self, event: Any) -> None:
        if event.terminal:
            self.fail(event.error or ConnectionError())
        elif self.ready.is_set() and not self.deadline:
            self.deadline = asyncio.get_running_loop().call_later(120, self.fail, ConnectionError())

    def fail(self, error: Exception) -> None:
        if not self.lost.is_set():
            self.error = error
            self.lost.set()
            self.ready.set()
            if self.posts is not None:
                self.posts.put_nowait({})

    async def connect(self) -> None:
        self.serving = asyncio.create_task(self.socket.start())
        self.serving.add_done_callback(self.stopped)
        await self.ready.wait()
        if self.lost.is_set():
            raise self.error

    def stopped(self, task: asyncio.Task) -> None:
        if not task.cancelled():
            error = task.exception()
            self.fail(error if isinstance(error, Exception) else ConnectionError())

    async def receive(self, event: Any) -> Any:
        if self.posts is not None and not self.lost.is_set() and self.posts.qsize() < 64:
            self.posts.put_nowait(event.body.model_dump(by_alias=True, exclude_none=True))
            return self.models.InvokeResponse()
        if self.reading and not self.lost.is_set():
            done = asyncio.get_running_loop().create_future()
            self.incoming.put_nowait((event.body.model_dump(by_alias=True, exclude_none=True), done))
            return self.models.InvokeResponse(status=await asyncio.shield(done))
        return self.models.InvokeResponse(status=503)

    async def close(self) -> None:
        if self.deadline:
            self.deadline.cancel()
        if self.serving:
            self.serving.cancel()
            await asyncio.gather(self.serving, return_exceptions=True)
        await asyncio.gather(self.socket.stop(), self.api.http.http.aclose(), self.http.aclose())
