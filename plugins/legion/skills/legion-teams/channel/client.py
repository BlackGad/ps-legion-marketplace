import asyncio
from importlib import import_module
from time import monotonic
from typing import Any

import httpx

from .graph import Graph


class KeyRefusedError(Exception):
    pass


class ChannelError(Exception):
    pass


def status(error: Exception) -> int | None:
    return getattr(error, "status_code", None) or getattr(getattr(error, "response", None), "status_code", None)


def detail(error: Exception) -> dict:
    if isinstance(error, KeyRefusedError) or status(error) == 401:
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
        auth = import_module("microsoft_teams.apps.token_manager")
        self.keys = keys
        self.http = httpx.AsyncClient(timeout=20)
        self.tokens: dict[str, tuple[float, str]] = {}
        credentials = self.models.TokenCredentials(client_id=keys["client_id"], tenant_id=keys["tenant_id"], token=self.token)
        manager = auth.TokenManager(credentials)
        self.graph = Graph(self.http, manager.get_graph_token)
        self.api = self.models.ApiClient("https://smba.trafficmanager.net/teams", token_provider=apps.AppTokenProvider(manager))
        self.socket = apps.SocketModeAdapter(process_activity=self.receive, get_app_token=manager.get_bot_token, client_id=keys["client_id"])
        self.socket.events.on("ready", self.connected)
        self.socket.events.on("disconnected", self.disconnected)
        self.ready = asyncio.Event()
        self.lost = asyncio.Event()
        self.error: Exception = ConnectionError()
        self.serving: asyncio.Task[None] | None = None
        self.posts: asyncio.Queue[dict] | None = None

    async def token(self, scope: str, _tenant: str) -> str:
        # The SDK's default credential provider performs blocking discovery during connect.
        until, value = self.tokens.get(scope, (0, ""))
        if until <= monotonic():
            url = f"https://login.microsoftonline.com/{self.keys['tenant_id']}/oauth2/v2.0/token"
            response = await self.http.post(url, data={"grant_type": "client_credentials", "client_id": self.keys["client_id"], "client_secret": self.keys["client_secret"], "scope": scope})
            if response.status_code in (400, 401, 403):
                self.fail(KeyRefusedError())
                raise self.error
            data = response.raise_for_status().json()
            value = data["access_token"]
            self.tokens[scope] = (monotonic() + int(data["expires_in"]) - 300, value)
        return value

    async def check_team(self, team: str, writer: str, channel: str | None = None) -> str:
        general = await self.graph.primary(team)
        if channel is not None and channel != general:
            return ""
        page = await self.api.conversations.get_paged_members(general)
        if page.continuation_token or [member.aad_object_id for member in page.members] != [writer]:
            raise ChannelError("Use a private team where you are the only member.")
        return general

    def connected(self, _event: Any) -> None:
        if self.socket.status == "ready":
            self.ready.set()

    def disconnected(self, event: Any) -> None:
        self.fail(event.error or ConnectionError())

    def fail(self, error: Exception) -> None:
        if not self.lost.is_set():
            self.error = error
            self.lost.set()
            self.ready.set()
            if self.posts is not None:
                self.posts.put_nowait({})

    async def serve(self) -> None:
        try:
            await self.socket.start()
        except Exception as error:
            self.fail(error)
        else:
            self.fail(ConnectionError())

    async def connect(self) -> None:
        self.serving = asyncio.create_task(self.serve())
        await self.ready.wait()
        if self.lost.is_set():
            raise self.error

    async def receive(self, event: Any) -> Any:
        if self.posts is not None and not self.lost.is_set() and self.posts.qsize() < 64:
            self.posts.put_nowait(event.body.model_dump(by_alias=True, exclude_none=True))
            return self.models.InvokeResponse()
        # Reading starts here in the next part. Do not confirm delivery yet.
        return self.models.InvokeResponse(status=503)

    async def close(self) -> None:
        if self.serving:
            self.serving.cancel()
            await asyncio.gather(self.serving, return_exceptions=True)
        await asyncio.gather(self.socket.stop(), self.api.http.http.aclose(), self.http.aclose())
