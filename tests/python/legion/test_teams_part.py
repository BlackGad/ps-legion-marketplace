import asyncio
import importlib.util
import json
import logging
import sys
import time
from collections.abc import AsyncIterator
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
import truststore
from conftest import REPO

pytest.importorskip("microsoft_teams.apps")

SKILL = REPO / "plugins/legion/skills/legion-teams"
CLIENT, TENANT, TEAM, OWNER, OTHER = (str(UUID(int=i)) for i in range(1, 6))
GENERAL = "19:main@thread.tacv2"
CHANNEL = "19:second@thread.tacv2"
ADD = {"kind": "command", "command": "topic_add", "topic": "one", "name": "Work"}
MESSAGE = {"kind": "message", "text": "Hello"}
pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class Network:
    def __init__(self) -> None:
        self.members = [OWNER]
        self.more = False
        self.channels: list[dict] = []
        self.changes: list[tuple[str, dict]] = []
        self.sent: list[tuple[str, dict]] = []
        self.faults: list[Any] = []
        self.headers: dict[str, str] = {}
        self.logins = self.lists = 0
        self.login_fault: Any = None
        self.denied = False
        self.block = ""
        self.blocked = asyncio.Event()
        self.cancelled = asyncio.Event()
        self.stopped = False
        self.events = SimpleNamespace(on=self.on)
        self.handlers: dict = {}
        self.status = "connecting"

    def on(self, name: str, handler: Any) -> None:
        self.handlers[name] = handler

    def adapter(self, **options: Any) -> "Network":
        self.receive = options["process_activity"]
        self.login = options["get_app_token"]
        return self

    async def pause(self, operation: str) -> None:
        if self.block == operation:
            self.blocked.set()
            try:
                await asyncio.Future()
            finally:
                self.cancelled.set()

    async def start(self) -> None:
        await self.pause("connect")
        await self.login()
        self.status = "ready"
        self.handlers["ready"](None)
        await asyncio.Future()

    async def stop(self) -> None:
        self.stopped = True

    async def graph(self, request: httpx.Request, **_kwargs: Any) -> httpx.Response:
        path = request.url.path
        if path.endswith("/token"):
            await self.pause("login")
            self.logins += 1
            if isinstance(self.login_fault, Exception):
                raise self.login_fault
            if self.login_fault:
                return httpx.Response(self.login_fault, request=request)
            if self.denied:
                return httpx.Response(401, request=request, json={"error": "invalid_client"})
            dummy = import_module("jwt").encode({}, key=None, algorithm="none")
            return httpx.Response(200, request=request, json={"access_token": dummy, "expires_in": 3600})
        assert path.startswith(f"/v1.0/teams/{TEAM}/")
        if path.endswith("/primaryChannel"):
            return httpx.Response(200, request=request, json={"id": GENERAL})
        if request.method == "GET":
            assert path.endswith("/channels")
            self.lists += 1
            return httpx.Response(200, request=request, json={"value": self.channels})
        body = json.loads(request.content)
        self.changes.append((path, body))
        if request.method == "PATCH":
            return httpx.Response(204, request=request)
        channel = body | {"id": f"created-{len(self.channels)}"}
        if self.faults:
            code = self.faults.pop(0)
            if code == 503:
                self.channels.append(channel)
            return httpx.Response(code, request=request, json={"error": {"code": "NameAlreadyExists"}})
        self.channels.append(channel)
        return httpx.Response(201, request=request, json=channel)

    async def sdk(self, method: str, url: str, **kwargs: Any) -> Any:
        http = import_module("httpx2")
        request = http.Request(method, url)
        if url.endswith("/pagedMembers"):
            assert f"/{GENERAL}/" in url
            data = {"members": [{"id": "29:user", "objectId": member} for member in self.members], "continuationToken": "more" if self.more else None}
        elif "/v3/teams/" in url:
            data = {"id": GENERAL, "aadGroupId": TEAM, "name": "Private"}
        else:
            self.sent.append((url, kwargs["json"]))
            await self.pause("send")
            if self.faults and (code := self.faults.pop(0)):
                if isinstance(code, Exception):
                    raise code
                return http.Response(code, request=request, headers=self.headers, json={})
            data = {"id": str(len(self.sent))}
        return http.Response(200, request=request, json=data)

    async def post(self, **extra: Any) -> int:
        data = {
            "type": "message",
            "id": "41",
            "channelId": "msteams",
            "text": "123 456",
            "timestamp": "2001-01-01T00:00:00Z",
            "serviceUrl": "https://example.invalid",
            "conversation": {"id": GENERAL + ";messageid=41", "conversationType": "channel", "tenantId": TENANT},
            "channelData": {"team": {"id": GENERAL, "aadGroupId": TEAM}, "channel": {"id": GENERAL}, "replyChain": {"id": "41"}},
            "from": {"id": "29:user", "aadObjectId": OWNER, "name": "Writer"},
            "recipient": {"id": "28:bot"},
            "attachments": [{"contentType": "text/html", "content": "<p>123 456</p>"}],
            "entities": [{"type": "clientInfo"}],
        }
        body = import_module("microsoft_teams.apps.events").CoreActivity.model_validate(data | extra)
        return (await self.receive(SimpleNamespace(body=body))).status


class Pipe:
    def __init__(self, folder: Path, network: Network, module: Any) -> None:
        self.folder = folder
        self.network = network
        self.keys = {"client_id": CLIENT, "tenant_id": TENANT, "client_secret": uuid4().hex}
        self.lines: asyncio.Queue[bytes] = asyncio.Queue()
        self.frames: asyncio.Queue[dict] = asyncio.Queue()
        self.module = module
        self.start()

    def start(self) -> None:
        program = self.module.TeamsProgram(self.lines.get, lambda line: self.frames.put_nowait(json.loads(line)))
        self.task = asyncio.create_task(program.run())

    def feed(self, **frame: Any) -> None:
        self.lines.put_nowait(json.dumps(frame).encode() + b"\n")

    async def next(self) -> dict:
        return await asyncio.wait_for(self.frames.get(), 4)

    async def close(self) -> None:
        self.lines.put_nowait(b"")
        await asyncio.wait_for(self.task, 4)

    def connect(self) -> None:
        self.feed(id=1, call="open", data={"secrets": self.keys, "writer": OWNER, "place": TEAM, "folder": str(self.folder)})

    async def open(self) -> None:
        self.connect()
        assert await self.next() == {"id": 1, "result": None}

    async def entry(self, data: dict) -> dict:
        self.feed(id=2, call="entry", data=data)
        return (await self.next())["result"]

    async def pair(self, bad: str = "") -> None:
        self.feed(id=1, call="pair", data=None)
        for field, value in self.keys.items():
            frame = await self.next()
            assert frame["call"] == "ask"
            assert frame["data"]["secret_name"] == field
            self.feed(id=frame["id"], result=" " if bad == field else value)
            if bad == field:
                return
        for name in ("show", "code", "wait"):
            frame = await self.next()
            assert frame["call"] == name
            self.feed(id=frame["id"], result="123456" if name == "code" else None)


@pytest.fixture
async def pipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Pipe]:
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setattr(logging.root.manager, "disable", sys.maxsize)
    network = Network()
    monkeypatch.setattr(import_module("microsoft_teams.apps"), "SocketModeAdapter", network.adapter)
    monkeypatch.setattr(import_module("httpx2").AsyncClient, "request", network.sdk)
    monkeypatch.setattr(httpx.AsyncClient, "send", network.graph)
    spec = importlib.util.spec_from_file_location("test_teams_program", SKILL / "channel/__init__.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    session = Pipe(tmp_path, network, module)
    try:
        yield session
    finally:
        if not session.task.done():
            await session.close()


@pytest.mark.parametrize("field", ["client_id", "tenant_id", "client_secret"])
async def test_invalid_secret_stops_before_next_question(pipe: Pipe, field: str) -> None:
    await pipe.pair(field)
    assert (await pipe.next())["error"]["code"] == "key"


async def test_pair_only_a_plain_new_post_in_general(pipe: Pipe) -> None:
    await pipe.pair()

    async def refused(**fields: Any) -> None:
        await pipe.network.post(**fields)
        frame = await pipe.next()
        assert frame["call"] == "wait"
        assert frame["data"]["text"].endswith(".")
        pipe.feed(id=frame["id"], result=None)

    await pipe.network.post(text="654321", attachments=[])
    for kind in ("personal", "groupChat"):
        await refused(conversation={"conversationType": kind, "id": GENERAL, "tenantId": TENANT})
    await refused(conversation={"conversationType": "channel", "id": GENERAL, "tenantId": OTHER})
    await refused(conversation={"conversationType": "channel", "id": CHANNEL, "tenantId": TENANT}, channelData={"team": {"aadGroupId": TEAM}, "channel": {"id": CHANNEL}})
    await refused(channelData={"team": {"aadGroupId": TEAM}, "channel": {"id": GENERAL}, "teamsChannelId": CHANNEL})
    await refused(**{"from": {"id": "29:", "aadObjectId": OWNER}})
    await refused(channelData={"team": {"aadGroupId": TEAM}, "channel": {"id": GENERAL}, "replyChain": {"id": "12"}})
    await refused(replyToId="12")
    await refused(forwarded=True)
    await refused(channelData={"team": {"aadGroupId": TEAM}, "channel": {"id": GENERAL}, "onBehalfOf": [{"id": "29:user"}]})
    await refused(entities=[{"type": "messageReference"}])
    await refused(attachments=[{"contentType": "unknown"}])
    for html in ("<blockquote>123 456</blockquote>", "<p>654321</p>"):
        await refused(attachments=[{"contentType": "text/html", "content": html}])
    await refused(entities=[{"type": "mention"}])
    await refused(text="<at>Bot</at> 123456", entities=[{"type": "mention", "mentioned": {"id": "28:other"}, "text": "<at>Bot</at>"}], attachments=[])
    await refused(channelData={"team": {"aadGroupId": OTHER}, "channel": {"id": GENERAL}})
    await pipe.network.post(**{"from": {"id": "29:user", "aadObjectId": OWNER, "name": "Accepted"}})
    proof = (await pipe.next())["result"]
    account = proof.pop("account")
    assert account
    assert all(value not in account for value in pipe.keys.values())
    assert proof == {"person": "Accepted", "writer": OWNER, "place": TEAM, "address": "Private", "code": "123456"}


async def test_pair_normal_teams_fields(pipe: Pipe) -> None:
    await pipe.pair()
    await pipe.network.post(
        localTimezone="UTC",
        rawTimestamp="old",
        textFormat="markdown",
        replyToId="41",
        text="<at>Bot</at> 123 456\n",
        entities=[{"type": "mention", "mentioned": {"id": "28:bot"}, "text": "<at>Bot</at>"}],
        attachments=[{"contentType": "text/html", "content": '<p style="color:red"><at id="0">Bot</at><b>123&nbsp;456</b></p>\n', "id": "1"}],
        channelData={"team": {"id": GENERAL}, "channel": {"id": GENERAL}, "settings": {}},
        **{"from": {"id": "29:user", "aadObjectId": OWNER, "properties": {}}},
    )
    assert (await pipe.next())["result"]["place"] == TEAM


async def test_pair_refuses_second_member(pipe: Pipe) -> None:
    pipe.network.members.append(OTHER)
    await pipe.pair()
    await pipe.network.post()
    assert (await pipe.next())["call"] == "wait"


@pytest.mark.parametrize(("members", "more"), [([], False), ([OTHER], False), ([OWNER, OTHER], False), ([OWNER], True)])
async def test_open_requires_exactly_the_writer(pipe: Pipe, members: list[str], more: bool) -> None:
    pipe.network.members, pipe.network.more = members, more
    pipe.connect()
    assert (await pipe.next())["error"]["code"] == "channel"


async def test_pair_refused_secret_never_shows_code(pipe: Pipe) -> None:
    pipe.network.denied = True
    pipe.feed(id=1, call="pair", data=None)
    for value in pipe.keys.values():
        pipe.feed(id=(await pipe.next())["id"], result=value)
    assert (await pipe.next())["error"]["code"] == "key"


async def test_bad_login(pipe: Pipe) -> None:
    pipe.network.denied = True
    pipe.connect()
    assert (await pipe.next())["error"]["code"] == "key"


@pytest.mark.parametrize("terminal", [True, False])
async def test_lost_region_reports_problem(pipe: Pipe, monkeypatch: pytest.MonkeyPatch, terminal: bool) -> None:
    await pipe.open()
    loop = asyncio.get_running_loop()
    clock, now = loop.time, 0
    monkeypatch.setattr(loop, "time", lambda: clock() + now)
    disconnect = pipe.network.handlers["disconnected"]
    disconnect(SimpleNamespace(terminal=False, error=None))
    assert (await pipe.entry(MESSAGE))["status"] == "arrived"
    pipe.network.handlers["ready"](None)
    now += 121
    assert (await pipe.entry(MESSAGE))["status"] == "arrived"
    disconnect(SimpleNamespace(terminal=terminal, error=None))
    if not terminal:
        now += 119
        disconnect(SimpleNamespace(terminal=False, error=None))
        assert (await pipe.entry(MESSAGE))["status"] == "arrived"
        now += 2
    frame = await pipe.next()
    assert frame["call"] == "problem"
    assert frame["data"]["code"] == "connection"


async def test_live_activity_waits_for_reader(pipe: Pipe) -> None:
    await pipe.open()
    assert await pipe.network.post() == 503
    assert not pipe.network.sent
    assert pipe.frames.empty()


@pytest.mark.parametrize("operation", ["login", "connect", "send"])
async def test_eof_cancels_provider_work(pipe: Pipe, operation: str) -> None:
    pipe.network.block = operation
    if operation == "send":
        await pipe.open()
        pipe.feed(id=2, call="entry", data=MESSAGE)
    else:
        pipe.connect()
    await asyncio.wait_for(pipe.network.blocked.wait(), 4)
    await pipe.close()
    assert pipe.network.cancelled.is_set()
    assert pipe.network.stopped


async def test_topic_survives_restart_and_delete_frees_channel(pipe: Pipe) -> None:
    await pipe.open()
    result = await pipe.entry(ADD)
    assert result == {"status": "done", "topic_id": "created-0"}
    await pipe.close()
    pipe.start()
    await pipe.open()
    assert await pipe.entry(ADD) == result
    assert await pipe.entry(ADD | {"command": "topic_delete"}) == {"status": "done"}
    await pipe.close()
    pipe.start()
    await pipe.open()
    second = ADD | {"topic": "two"}
    assert await pipe.entry(second) == result
    assert await pipe.entry(second | {"command": "topic_update", "name": "Renamed"}) == {"status": "done"}
    assert [body["displayName"] for _, body in pipe.network.changes] == ["Work", "Renamed"]
    assert pipe.network.changes[-1][0].endswith("/created-0")


async def test_reuse_only_a_free_standard_channel(pipe: Pipe) -> None:
    pipe.network.channels = [{"membershipType": "standard", "id": CHANNEL, "displayName": "work"}]
    await pipe.open()
    assert (await pipe.entry(ADD))["topic_id"] == CHANNEL
    assert (await pipe.entry(ADD | {"topic": "two"}))["topic_id"] != CHANNEL
    assert pipe.network.changes[0][1] == {"displayName": "Work (2)", "membershipType": "standard"}
    await pipe.entry(MESSAGE | {"topic": "one"})
    assert f"/{CHANNEL}/" in pipe.network.sent[0][0]


@pytest.mark.parametrize(("name", "clean"), [("._#Bad,+?.", "Bad"), ("X" * 60, "X" * 50), ("CON", "Topic CON"), ("...", "Topic")])
async def test_clean_channel_name(pipe: Pipe, name: str, clean: str) -> None:
    await pipe.open()
    await pipe.entry(ADD | {"name": name})
    assert pipe.network.changes[0][1]["displayName"] == clean


@pytest.mark.parametrize(("channel", "kind"), [(GENERAL, "standard"), (CHANNEL, "private"), (CHANNEL, "shared")])
async def test_add_reserves_general_and_avoids_nonstandard_channels(pipe: Pipe, channel: str, kind: str) -> None:
    pipe.network.channels = [{"membershipType": kind, "id": channel, "displayName": "Work"}]
    await pipe.open()
    assert (await pipe.entry(ADD))["topic_id"] == "created-1"


async def test_unclear_create_is_found_on_retry(pipe: Pipe) -> None:
    await pipe.open()
    pipe.network.faults = [503]
    assert await pipe.entry(ADD) == {"status": "retry"}
    assert (await pipe.entry(ADD))["topic_id"] == "created-0"
    assert len(pipe.network.changes) == 1


async def test_reply_remembers_thread_and_news_starts_a_post(pipe: Pipe) -> None:
    await pipe.open()
    await pipe.entry(MESSAGE | {"message": "70"})
    await pipe.close()
    pipe.start()
    await pipe.open()
    await pipe.entry(MESSAGE | {"message": "1"})
    await pipe.entry(MESSAGE)
    assert [url.split("/conversations/")[1] for url, _ in pipe.network.sent] == [GENERAL + ";messageid=70/activities"] * 2 + [GENERAL + "/activities"]
    assert "Hello" not in (pipe.folder / "state.json").read_text()


async def test_long_plain_text_stays_in_one_thread(pipe: Pipe) -> None:
    await pipe.open()
    pieces = ["*bold?* <a> & " * 900 + "\n\n", "🚀" * 14000 + "\n", "x" * 15000]
    text = "".join(pieces) + "\n\n"
    assert await pipe.entry(MESSAGE | {"text": text}) == {"status": "arrived", "message_ids": ["1", "2", "3"]}
    first, *rest = pipe.network.sent
    assert ";" not in first[0]
    assert all(";messageid=1/" in url for url, _ in rest)
    assert all(body["textFormat"] == "plain" for _, body in pipe.network.sent)
    assert [body["text"] for _, body in pipe.network.sent] == pieces


@pytest.mark.parametrize(
    ("fault", "result"), [(429, {"status": "retry"}), (503, {"status": "unconfirmed"}), (413, {"status": "failed", "reason": "too_large"}), (400, {"status": "failed", "reason": "rejected"})]
)
async def test_send_outcome(pipe: Pipe, fault: int, result: dict) -> None:
    await pipe.open()
    pipe.network.faults = [fault]
    assert await pipe.entry(MESSAGE) == result
    assert len(pipe.network.sent) == 1


@pytest.mark.parametrize(("fault", "status"), [(429, "failed"), (503, "unconfirmed")])
async def test_partial_send_never_retries(pipe: Pipe, fault: int, status: str) -> None:
    await pipe.open()
    pipe.network.faults = [0, fault]
    result = await pipe.entry(MESSAGE | {"text": "a" * 15001})
    assert result["status"] == status
    assert result["message_ids"] == ["1"]
    assert len(pipe.network.sent) == 2


async def test_send_refused_permission_only_rejects_entry(pipe: Pipe) -> None:
    await pipe.open()
    pipe.network.faults = [403]
    assert await pipe.entry(MESSAGE) == {"status": "failed", "reason": "rejected"}
    assert (await pipe.entry(MESSAGE))["status"] == "arrived"


@pytest.mark.parametrize("entry", [MESSAGE, ADD])
async def test_refresh_once_on_401(pipe: Pipe, entry: dict) -> None:
    await pipe.open()
    pipe.network.faults = [401]
    assert (await pipe.entry(entry))["status"] in ("arrived", "done")
    assert pipe.network.logins == 3
    pipe.network.faults = [401, 401]
    assert await pipe.entry(entry | {"topic": "two"} if entry == ADD else entry) == {"status": "retry"}
    assert (await pipe.next())["data"]["code"] == "connection"


@pytest.mark.parametrize("fault", [503, httpx.ConnectError("offline"), "ConnectError", "ConnectTimeout", "PoolTimeout", "ProxyError"])
async def test_never_sent(pipe: Pipe, monkeypatch: pytest.MonkeyPatch, fault: Any) -> None:
    await pipe.open()
    if isinstance(fault, str):
        offline = getattr(import_module("httpx2"), fault)("offline")
        pipe.network.faults = [offline, 0, offline]
    else:
        later = time.time() + 4000
        monkeypatch.setattr(time, "time", lambda: later)
        pipe.network.login_fault = fault
    assert await pipe.entry(MESSAGE) == {"status": "retry"}
    if isinstance(fault, str):
        assert await pipe.entry(MESSAGE | {"text": "a" * 15001}) == {"status": "failed", "reason": "unavailable", "message_ids": ["2"]}
    else:
        assert not pipe.network.sent


async def test_taken_name_rechecks_list_before_rejection(pipe: Pipe, monkeypatch: pytest.MonkeyPatch) -> None:
    await pipe.open()
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    pipe.network.faults = [503, 400, 400]
    assert await pipe.entry(ADD) == {"status": "retry"}
    pipe.network.channels.clear()
    assert await pipe.entry(ADD) == {"status": "failed", "reason": "rejected"}
    assert pipe.network.lists == 3


async def test_rate_limit_before_and_after_first_piece(pipe: Pipe, monkeypatch: pytest.MonkeyPatch) -> None:
    await pipe.open()
    pause = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pause)
    pipe.network.headers = {"Retry-After": "7"}
    pipe.network.faults = [429, 0, 429, 0, 0, 429]
    before = time.time()
    assert await pipe.entry(MESSAGE) == {"status": "retry", "retry_at": pytest.approx(before + 7, abs=1)}
    assert await pipe.entry(MESSAGE | {"text": "x" * 15001}) == {"status": "arrived", "message_ids": ["2", "4"]}
    pause.assert_awaited_once_with(7)
    pipe.network.headers = {"Retry-After": "31"}
    assert await pipe.entry(MESSAGE | {"text": "x" * 15001}) == {"status": "failed", "reason": "unavailable", "message_ids": ["5"]}


async def test_write_failure_keeps_delivery(pipe: Pipe) -> None:
    await pipe.open()
    (pipe.folder / "state.json").mkdir()
    assert await pipe.entry(MESSAGE | {"text": "x" * 15001}) == {"status": "arrived", "message_ids": ["1", "2"]}


@pytest.mark.parametrize("library", ["httpx", "httpx2"])
async def test_http_client_options(pipe: Pipe, monkeypatch: pytest.MonkeyPatch, library: str) -> None:
    module = import_module(library)
    create = module.AsyncClient
    options = {}

    def client(**kwargs: Any) -> Any:
        options.update(kwargs)
        return create(**kwargs)

    monkeypatch.setattr(module, "AsyncClient", client)
    await pipe.open()
    if library == "httpx":
        assert isinstance(options.get("verify"), truststore.SSLContext)
    else:
        assert options["timeout"] == 20


async def test_reaction_and_unknown_emoji(pipe: Pipe) -> None:
    await pipe.open()
    reaction = {"kind": "reaction", "message": "41", "emoji": "👀"}
    assert await pipe.entry(reaction) == {"status": "done"}
    assert pipe.network.sent[0][0].endswith("/activities/41/reactions/1f440_eyes")
    assert await pipe.entry(reaction | {"emoji": "?"}) == {"status": "failed", "reason": "unsupported"}
    assert len(pipe.network.sent) == 1
