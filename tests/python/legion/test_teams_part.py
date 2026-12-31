import asyncio
import hashlib
import importlib.util
import json
import logging
import sys
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from email.utils import formatdate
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
from legion.host._skill_inbox import SkillInbox
from legion.services.post.channels import (
    Capabilities,
    Channel,
    SkillLibrary,
    Topic,
)
from legion.services.post.letters import Reader
from post_fixtures import (
    TEST_BINDING,
    open_test_post,
    set_test_channel,
    set_test_topic,
)
from test_post_topics import Clock, submit
from waiting import eventually

pytest.importorskip("microsoft_teams.apps")

SKILL = REPO / "plugins/legion/skills/legion-teams"
CLIENT, TENANT, TEAM, OWNER, OTHER = (str(UUID(int=i)) for i in range(1, 6))
NOW = int(time.time())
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
        self.now = NOW
        self.channels: list[dict] = []
        self.history: dict[str, dict | int] = {}
        self.reads: list[str] = []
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
        self.status = "idle"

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
        self.status = "connecting"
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
        headers = {"Date": formatdate(self.now, usegmt=True)}
        assert path.startswith(f"/v1.0/teams/{TEAM}/")
        if path.endswith("/primaryChannel"):
            return httpx.Response(200, request=request, headers=headers, json={"id": GENERAL})
        if request.method == "GET":
            if "/messages" in path:
                key = path.split("/channels/")[1]
                self.reads.append(key)
                await self.pause("history")
                page = self.history.get(key, {"value": []})
                if isinstance(page, int):
                    return httpx.Response(page, request=request)
                if key.endswith("/messages"):
                    assert request.url.params["$expand"] == "replies"
                return httpx.Response(200, request=request, headers=headers, json=page)
            assert path.endswith("/channels")
            self.lists += 1
            return httpx.Response(200, request=request, headers=headers, json={"value": self.channels})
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
        return httpx.Response(201, request=request, headers=headers, json=channel)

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
        return (await asyncio.wait_for(self.receive(SimpleNamespace(body=body)), 4)).status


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
        self.feed(id=1, call="open", data={"options": {}, "secrets": self.keys, "writer": OWNER, "place": TEAM, "folder": str(self.folder)})

    async def open(self) -> None:
        self.connect()
        assert await self.next() == {"id": 1, "result": None}

    async def letter(self, **receipt: Any) -> dict:
        frame = await self.next()
        assert frame["call"] == "letter"
        self.feed(id=frame["id"], result={"status": "accepted"} | receipt)
        return frame["data"]

    async def live(self, **fields: Any) -> dict:
        task = asyncio.create_task(self.network.post(**fields))
        letter = await self.letter()
        assert await task == 200
        return letter

    async def restart(self) -> None:
        await self.close()
        self.start()
        await self.open()

    async def entry(self, data: dict) -> dict:
        self.feed(id=2, call="entry", data=data)
        return (await self.next())["result"]

    async def pair(self) -> None:
        self.feed(id=1, call="pair", data={"options": {}, "secrets": self.keys})
        for name in ("show", "code", "wait"):
            frame = await self.next()
            assert frame["call"] == name
            self.feed(id=frame["id"], result="123456" if name == "code" else None)


@pytest.fixture
async def unopened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Pipe]:
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setattr(logging.root.manager, "disable", sys.maxsize)
    network = Network()
    monkeypatch.setattr(time, "time", lambda: NOW + 0.5)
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


@pytest.fixture
async def pipe(unopened: Pipe) -> Pipe:
    await unopened.open()
    return unopened


async def test_pair_with_hidden_fields_from_connect_page(unopened: Pipe) -> None:
    fields = SkillLibrary().kinds()["teams"].fields
    assert list(fields) == ["client_id", "tenant_id", "client_secret"]
    assert all(field.required and field.write_only for field in fields.values())
    await unopened.pair()
    await unopened.network.post()
    assert (await unopened.next())["result"]["account"] == hashlib.sha256(CLIENT.encode()).hexdigest()


async def test_options_sign_in_without_socket_or_prompts(unopened: Pipe) -> None:
    unopened.feed(id=1, call="pair", data={"options": {}, "secrets": unopened.keys, "expected_account": "another-bot"})
    assert await unopened.next() == {"id": 1, "result": {"account": hashlib.sha256(CLIENT.encode()).hexdigest()}}
    assert unopened.network.logins == 1
    assert unopened.network.status == "idle"


@pytest.mark.parametrize(("field", "value"), [("client_id", "invalid"), ("tenant_id", "invalid"), ("client_secret", " "), ("client_secret", "a\nb")])
async def test_invalid_value_stops_before_sign_in(unopened: Pipe, field: str, value: str) -> None:
    unopened.feed(id=1, call="pair", data={"options": {}, "secrets": unopened.keys | {field: value}})
    assert (await unopened.next())["error"]["code"] == "key"
    assert unopened.network.logins == 0


async def test_pair_only_a_plain_new_post_in_general(unopened: Pipe) -> None:
    await unopened.pair()

    async def refused(**fields: Any) -> None:
        await unopened.network.post(**fields)
        frame = await unopened.next()
        assert frame["call"] == "wait"
        assert frame["data"]["text"].endswith(".")
        unopened.feed(id=frame["id"], result=None)

    await unopened.network.post(text="654321", attachments=[])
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
    await refused(channelData=source() | {"eventType": "editMessage"})
    await refused(entities=[{"type": "unknown"}])
    await refused(entities=[{"type": "messageReference"}])
    await refused(attachments=[{"contentType": "unknown"}])
    await refused(attachments=[IMAGE, *html("123 456" + WINK)])
    await refused(attachments=html("123 456" + WINK))
    for markup in ("<blockquote>123 456</blockquote>", "<p>654321</p>"):
        await refused(attachments=html(markup))
    await refused(entities=[{"type": "mention"}])
    await refused(text="<at>Bot</at> 123456", entities=[{"type": "mention", "mentioned": {"id": "28:other"}, "text": "<at>Bot</at>"}], attachments=[])
    await refused(channelData={"team": {"aadGroupId": OTHER}, "channel": {"id": GENERAL}})
    unopened.network.members.append(OTHER)
    await refused()
    unopened.network.members = [OWNER]
    await unopened.network.post(**{"from": {"id": "29:user", "aadObjectId": OWNER, "name": "Accepted"}})
    proof = (await unopened.next())["result"]
    account = proof.pop("account")
    assert account
    assert all(value not in account for value in unopened.keys.values())
    assert proof == {"person": "Accepted", "writer": OWNER, "place": TEAM, "address": "Private", "code": "123456"}


async def test_pair_normal_teams_fields(unopened: Pipe) -> None:
    await unopened.pair()
    await unopened.network.post(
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
    assert (await unopened.next())["result"]["place"] == TEAM


async def test_pair_wakes_on_disconnect(unopened: Pipe) -> None:
    await unopened.pair()
    unopened.network.handlers["disconnected"](SimpleNamespace(terminal=True, error=None))
    assert (await unopened.next())["error"]["code"] == "connection"


@pytest.mark.parametrize(("members", "more"), [([], False), ([OTHER], False), ([OWNER, OTHER], False), ([OWNER], True)])
async def test_open_requires_exactly_the_writer(unopened: Pipe, members: list[str], more: bool) -> None:
    unopened.network.members, unopened.network.more = members, more
    unopened.connect()
    assert (await unopened.next())["error"]["code"] == "channel"


@pytest.mark.parametrize("extra", [{}, {"expected_account": "paired-bot"}])
async def test_pair_refused_secret_never_shows_code(unopened: Pipe, extra: dict) -> None:
    unopened.network.denied = True
    unopened.feed(id=1, call="pair", data={"options": {}, "secrets": unopened.keys} | extra)
    assert (await unopened.next())["error"]["code"] == "key"


async def test_bad_login(unopened: Pipe) -> None:
    unopened.network.denied = True
    unopened.connect()
    assert (await unopened.next())["error"]["code"] == "key"


@pytest.mark.parametrize("terminal", [True, False])
async def test_lost_region_reports_problem(pipe: Pipe, monkeypatch: pytest.MonkeyPatch, terminal: bool) -> None:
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


@pytest.mark.parametrize("cancel", [False, True])
async def test_live_activity_waits_for_reader(pipe: Pipe, cancel: bool) -> None:
    first = asyncio.create_task(pipe.network.post())
    frame = await pipe.next()
    assert frame["call"] == "letter"
    second = asyncio.create_task(pipe.network.post(id="42"))
    assert (await pipe.entry(MESSAGE))["status"] == "arrived"
    assert not first.done()
    assert not second.done()
    if cancel:
        second.cancel()
        await asyncio.gather(second, return_exceptions=True)
    pipe.feed(id=frame["id"], result={"status": "accepted"})
    assert await first == 200
    assert (await pipe.letter())["id"] == "42"
    if not cancel:
        assert await second == 200


@pytest.mark.parametrize("operation", ["login", "connect", "send", "history"])
async def test_eof_cancels_provider_work(unopened: Pipe, operation: str) -> None:
    unopened.network.block = operation
    if operation == "history":
        await unopened.open()
        await unopened.restart()
    elif operation == "send":
        await unopened.open()
        unopened.feed(id=2, call="entry", data=MESSAGE)
    else:
        unopened.connect()
    await asyncio.wait_for(unopened.network.blocked.wait(), 4)
    await unopened.close()
    assert unopened.network.cancelled.is_set()
    assert unopened.network.stopped


async def test_topic_survives_restart_and_delete_frees_channel(pipe: Pipe) -> None:
    result = await pipe.entry(ADD)
    assert result == {"status": "done", "topic_id": "created-0"}
    await pipe.restart()
    assert await pipe.entry(ADD) == result
    assert await pipe.entry(ADD | {"command": "topic_delete"}) == {"status": "done"}
    pipe.network.reads.clear()
    await pipe.restart()
    assert await pipe.network.post(channelData=source(result["topic_id"])) == 200
    assert pipe.network.sent[0][1]["text"] == "Nobody reads this topic."
    assert pipe.network.reads == [MAIN]
    second = ADD | {"topic": "two"}
    assert await pipe.entry(second) == result
    assert await pipe.entry(second | {"command": "topic_update", "name": "Renamed"}) == {"status": "done"}
    assert [body["displayName"] for _, body in pipe.network.changes] == ["Work", "Renamed"]
    assert pipe.network.changes[-1][0].endswith("/created-0")


async def test_reuse_only_a_free_standard_channel(pipe: Pipe) -> None:
    pipe.network.channels = [{"membershipType": "standard", "id": CHANNEL, "displayName": "work"}]
    assert (await pipe.entry(ADD))["topic_id"] == CHANNEL
    assert (await pipe.entry(ADD | {"topic": "two"}))["topic_id"] != CHANNEL
    assert pipe.network.changes[0][1] == {"displayName": "Work (2)", "membershipType": "standard"}
    await pipe.entry(MESSAGE | {"topic": "one"})
    assert f"/{CHANNEL}/" in pipe.network.sent[0][0]


@pytest.mark.parametrize(("name", "clean"), [("._#Bad,+?.", "Bad"), ("X" * 60, "X" * 50), ("CON", "Topic CON"), ("...", "Topic")])
async def test_clean_channel_name(pipe: Pipe, name: str, clean: str) -> None:
    await pipe.entry(ADD | {"name": name})
    assert pipe.network.changes[0][1]["displayName"] == clean


@pytest.mark.parametrize(("channel", "kind"), [(GENERAL, "standard"), (CHANNEL, "private"), (CHANNEL, "shared")])
async def test_add_reserves_general_and_avoids_nonstandard_channels(pipe: Pipe, channel: str, kind: str) -> None:
    pipe.network.channels = [{"membershipType": kind, "id": channel, "displayName": "Work"}]
    assert (await pipe.entry(ADD))["topic_id"] == "created-1"


async def test_unclear_create_is_found_on_retry(pipe: Pipe) -> None:
    pipe.network.faults = [503]
    assert await pipe.entry(ADD) == {"status": "retry"}
    assert (await pipe.entry(ADD))["topic_id"] == "created-0"
    assert len(pipe.network.changes) == 1


async def test_reply_remembers_thread_and_news_starts_a_post(pipe: Pipe) -> None:
    await pipe.entry(MESSAGE | {"message": "70"})
    await pipe.restart()
    await pipe.entry(MESSAGE | {"message": "1"})
    await pipe.entry(MESSAGE)
    assert [url.split("/conversations/")[1] for url, _ in pipe.network.sent] == [GENERAL + ";messageid=70/activities"] * 2 + [GENERAL + "/activities"]
    assert "Hello" not in (pipe.folder / "state.json").read_text()


async def test_long_markdown_stays_in_one_thread(pipe: Pipe) -> None:
    intro = "**bold** & " * 900
    emoji = "🚀" * 14000
    last = "x" * 15000
    text = f"{intro}\n\n{emoji}\n{last}\n\n"
    assert await pipe.entry(MESSAGE | {"text": text}) == {"status": "arrived", "message_ids": ["1", "2", "3"]}
    first, *rest = pipe.network.sent
    assert ";" not in first[0]
    assert all(";messageid=1/" in url for url, _ in rest)
    assert all(body["textFormat"] == "markdown" for _, body in pipe.network.sent)
    assert [body["text"] for _, body in pipe.network.sent] == [intro + "\n\n", emoji + "\n\n", last]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("**One**\nTwo\n\nThree", "**One**\n\nTwo\n\nThree"),
        *[("Intro\n" + block, "Intro\n\n" + block) for block in ("- a\n- b", "1. a\n2. b", "| a |\n| - |\n| b |", "> a\n> b", "```py\na < b\n&amp;\n```")],
        ("<b> & &lt; &#60; &#x3c; `<b> &lt;`", "&lt;b> & &amp;lt; &amp;#60; &amp;#x3c; `<b> &lt;`"),
    ],
)
async def test_markdown_layout(pipe: Pipe, text: str, expected: str) -> None:
    await pipe.entry(MESSAGE | {"text": text})
    [(_, body)] = pipe.network.sent
    assert body["text"] == expected
    assert body["textFormat"] == "markdown"


@pytest.mark.parametrize(("unit", "rendered"), [("<", "&lt;"), ("&amp;", "&amp;amp;"), ("`" + "<" * 4000 + " a`", None)])
async def test_markdown_piece_limit(pipe: Pipe, unit: str, rendered: str | None) -> None:
    count = 16000 // len(unit) + 1
    await pipe.entry(MESSAGE | {"text": unit * count})
    parts = [body["text"] for _, body in pipe.network.sent]
    assert all(len(part) <= 15000 for part in parts)
    assert "".join(parts) == (rendered or unit) * count


@pytest.mark.parametrize("length", [100, 14984, 31000])
async def test_code_block_across_pieces(pipe: Pipe, length: int) -> None:
    intro = "<" * 3740
    code = "a < b\n" + "x" * length
    fenced = "```py\n" + code + "\n```"
    await pipe.entry(MESSAGE | {"text": intro + "\n" + fenced})
    first, *blocks = [body["text"] for _, body in pipe.network.sent]
    assert first.rstrip() == "&lt;" * 3740
    assert len(first) <= 15000
    assert all(len(block) <= 15000 for block in blocks)
    assert "".join(blocks) == fenced
    if len(fenced) <= 15000:
        assert len(blocks) == 1


@pytest.mark.parametrize(
    ("fault", "result"), [(429, {"status": "retry"}), (503, {"status": "unconfirmed"}), (413, {"status": "failed", "reason": "too_large"}), (400, {"status": "failed", "reason": "rejected"})]
)
async def test_send_outcome(pipe: Pipe, fault: int, result: dict) -> None:
    pipe.network.faults = [fault]
    assert await pipe.entry(MESSAGE) == result
    assert len(pipe.network.sent) == 1


@pytest.mark.parametrize(("fault", "status"), [(429, "failed"), (503, "unconfirmed")])
async def test_partial_send_never_retries(pipe: Pipe, fault: int, status: str) -> None:
    pipe.network.faults = [0, fault]
    result = await pipe.entry(MESSAGE | {"text": "a" * 15001})
    assert result["status"] == status
    assert result["message_ids"] == ["1"]
    assert len(pipe.network.sent) == 2


async def test_send_refused_permission_only_rejects_entry(pipe: Pipe) -> None:
    pipe.network.faults = [403]
    assert await pipe.entry(MESSAGE) == {"status": "failed", "reason": "rejected"}
    assert (await pipe.entry(MESSAGE))["status"] == "arrived"


@pytest.mark.parametrize("entry", [MESSAGE, ADD])
async def test_refresh_once_on_401(pipe: Pipe, entry: dict) -> None:
    pipe.network.faults = [401]
    assert (await pipe.entry(entry))["status"] in ("arrived", "done")
    assert pipe.network.logins == 3
    pipe.network.faults = [401, 401]
    assert await pipe.entry(entry | {"topic": "two"} if entry == ADD else entry) == {"status": "retry"}
    assert (await pipe.next())["data"]["code"] == "connection"


@pytest.mark.parametrize("fault", [503, httpx.ConnectError("offline"), "ConnectError", "ConnectTimeout", "PoolTimeout", "ProxyError"])
async def test_never_sent(pipe: Pipe, monkeypatch: pytest.MonkeyPatch, fault: Any) -> None:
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
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    pipe.network.faults = [503, 400, 400]
    assert await pipe.entry(ADD) == {"status": "retry"}
    pipe.network.channels.clear()
    assert await pipe.entry(ADD) == {"status": "failed", "reason": "rejected"}
    assert pipe.network.lists == 3


async def test_rate_limit_before_and_after_first_piece(pipe: Pipe, monkeypatch: pytest.MonkeyPatch) -> None:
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
    (pipe.folder / "state.json").unlink(missing_ok=True)
    (pipe.folder / "state.json").mkdir()
    assert await pipe.entry(MESSAGE | {"text": "x" * 15001}) == {"status": "arrived", "message_ids": ["1", "2"]}


@pytest.mark.parametrize("library", ["httpx", "httpx2"])
async def test_http_client_options(unopened: Pipe, monkeypatch: pytest.MonkeyPatch, library: str) -> None:
    module = import_module(library)
    create = module.AsyncClient
    options = {}

    def client(**kwargs: Any) -> Any:
        options.update(kwargs)
        return create(**kwargs)

    monkeypatch.setattr(module, "AsyncClient", client)
    await unopened.open()
    if library == "httpx":
        assert isinstance(options.get("verify"), truststore.SSLContext)
    else:
        assert options["timeout"] == 20


async def test_reaction_and_unknown_emoji(pipe: Pipe) -> None:
    reaction = {"kind": "reaction", "message": "41", "emoji": "👀"}
    assert await pipe.entry(reaction) == {"status": "done"}
    assert pipe.network.sent[0][0].endswith("/activities/41/reactions/1f440_eyes")
    assert await pipe.entry(reaction | {"emoji": "?"}) == {"status": "failed", "reason": "unsupported"}
    assert len(pipe.network.sent) == 1


def source(channel: str = GENERAL, root: str = "41", team: str = TEAM) -> dict:
    return {"team": {"id": GENERAL, "aadGroupId": team}, "channel": {"id": channel}, "replyChain": {"id": root}}


def html(content: str) -> list[dict]:
    return [{"contentType": "text/html", "content": content}]


MENTION = {"type": "mention", "mentioned": {"id": "28:bot"}, "text": "<at>Bot</at>"}
GUEST = {"type": "mention", "mentioned": {"id": "29:other"}, "text": "<at>Guest</at>"}
SPAN = '<span itemscope="" itemtype="http://schema.skype.com/Mention" itemid="0">{}</span>'
IMAGE = {"contentType": "image/*", "contentUrl": "https://example.invalid/image"}
LIST = '<p><at id="0">Bot</at></p><ul><li>bullet</li><li>list</li></ul><p>end</p>'
WINK = '<span><img itemtype="http://schema.skype.com/Emoji" alt="😉"></span>'


@pytest.mark.parametrize(
    ("text", "markup", "images", "expected"),
    [
        (None, WINK, [IMAGE], "😉"),
        (None, WINK * 2, [IMAGE], "😉😉"),
        ("Hi", "Hi" + WINK, [IMAGE], "Hi😉"),
        ("Hi😉", "Hi" + WINK, [IMAGE], "Hi😉"),
        ("Hello", "Hell o", [], "Hell o"),
        ("a b", "<h1>a</h1><hr><codeblock>b</codeblock>", [], "a\nb"),
        ("<at>Bot</at> bulletlistend", LIST, [], "bullet\nlist\nend"),
        ("<at>Bot</at> Hello", '<p><at id="0">Bot</at> Hello</p>', [], "Hello"),
        ("a\nb\nc", "<p>a<br>b</p><p>c</p>", [], "a\nb\nc"),
        ("Hi 🚀", '<p>Hi <emoji alt="🚀"></emoji></p>', [], "Hi 🚀"),
        ("Hi 🚀", '<p>Hi <img alt="🚀" itemtype="http://schema.skype.com/Emoji"></p>', [], "Hi 🚀"),
        ("https://example.invalid", '<a href="https://example.invalid">https://example.invalid</a>', [], "https://example.invalid"),
    ],
)
async def test_live_matches_history(pipe: Pipe, text: str | None, markup: str, images: list[dict], expected: str) -> None:
    mentions = [MENTION] if text and "<at>" in text else []
    attachments = images + html(markup) if text is None else html(markup) + images
    live = await pipe.live(text=text, attachments=attachments, entities=mentions)
    history = [{"id": 0, "mentioned": {"application": {"id": CLIENT}}}] if mentions else []
    pipe.network.history[MAIN] = {"value": [past(10, body={"contentType": "html", "content": markup}, mentions=history)]}
    await pipe.restart()
    old = await pipe.letter()
    assert live["manifest"]["text"] == old["manifest"]["text"] == expected
    assert "forwarded" not in live
    assert "forwarded" not in old
    assert not pipe.network.sent


@pytest.mark.parametrize(
    ("text", "attachments", "entities", "expected", "information"),
    [
        ("ab", html(""), [], "ab", True),
        ("ab", html("a<br>b") * 2, [], "ab", False),
        ("ab", html("a<br>b") + html("other"), [], "ab", True),
        ("Hello", html("Help"), [], "Hello", True),
        ("Hello", html("Help" + WINK), [], "Hello", True),
        ("ab", html("<blockquote>a<br>b</blockquote>"), [], "a\nb", True),
        ("a> b", html("a<br>&gt; b"), [], "a\n> b", True),
        ("ab", [*html("a<br>b"), {"contentType": "messageReference"}], [], "a\nb", True),
        ("ab", html('a<img itemtype="http://schema.skype.com/Emoji" alt="approve">b'), [], "ab", True),
        ("<at>Bot</at> ab", html('<at id="0">Bot</at> a<br>b'), [MENTION], "a\nb", False),
        ("<at>Bot</at> ab", html(SPAN.format("Bot") + " a<br>b"), [MENTION], "a\nb", False),
        ("<at>Guest</at> ab", html('<at id="0">Guest</at>a<br>b'), [GUEST], "<at>Guest</at> a\nb", True),
        ("<at>Guest</at> ab", html(SPAN.format("Guest") + "a<br>b"), [GUEST], "<at>Guest</at> a\nb", True),
        ("<at>Bot</at> ab", html(SPAN.format("Guest") + " a<br>b"), [MENTION], "ab", True),
        ("<at>Guest</at> ab", html(SPAN.format("Guest") + " a<br>b"), [MENTION], "<at>Guest</at> ab", True),
        ("<at>Bot</at> Ask <at>Guest</at>", [], [MENTION, GUEST], "Ask <at>Guest</at>", True),
        ("<at>Bot</at> > hello", [], [MENTION], "> hello", True),
        ("<at>Bot</at> > hello", html('<at id="0">Bot</at> &gt; hello'), [MENTION], "> hello", True),
        ("Hello", html("<blockquote>Hello</blockquote>"), [], "Hello", True),
        ("> Hello", html("&gt; Hello"), [], "> Hello", True),
        ("ab", html("<customemoji>a</customemoji>b"), [], "ab", True),
        *[("Hello", [{"contentType": kind, "content": "{}"}], [], "Hello", True) for kind in ("messageReference", "forwardedMessageReference")],
    ],
)
async def test_live_copy_origin(pipe: Pipe, text: str, attachments: list[dict], entities: list[dict], expected: str, information: bool) -> None:
    letter = await pipe.live(text=text, attachments=attachments, entities=entities)
    assert letter["manifest"]["text"] == expected
    assert letter.get("forwarded", False) is information


@pytest.mark.parametrize(
    ("fields", "forwarded"),
    [
        ({"phone": {"extra": 1}}, False),
        ({"forwarded": True}, True),
        ({"entities": [{"type": "something"}]}, True),
        ({"channelData": source() | {"onBehalfOf": [{"id": OTHER}]}}, True),
        ({"entities": [MENTION | {"mentioned": None}]}, True),
        ({"from": {"aadObjectId": OWNER}}, True),
        ({"recipient": None}, True),
        ({"channelData": source() | {"tenant": None}}, False),
        ({"channelData": source() | {"replyChain": None}}, False),
        ({"from": {"id": "other", "aadObjectId": OWNER}}, True),
    ],
)
async def test_live_words(pipe: Pipe, fields: dict, forwarded: bool) -> None:
    data = await pipe.live(text="Hello", attachments=html("<p><strong>Hello</strong></p>"), **fields)
    expected = {"id": "41", "writer": OWNER, "place": TEAM, "written_at": 978307200, "manifest": {"text": "Hello"}}
    assert data == (expected | {"forwarded": True} if forwarded else expected)
    assert "Hello" not in (pipe.folder / "state.json").read_text()


async def test_only_people_in_paired_team(pipe: Pipe) -> None:
    for fields in [
        {"type": "conversationUpdate"},
        {"channelData": source(team=OTHER)},
        {"conversation": {"id": GENERAL, "tenantId": TENANT, "conversationType": "personal"}},
        {"from": {"id": "28:bot", "role": "bot", "aadObjectId": OWNER}},
        {"channelData": {}},
    ]:
        assert await pipe.network.post(**fields) == 200
    assert pipe.frames.empty()


async def test_stranger_only_counted(pipe: Pipe) -> None:
    task = asyncio.create_task(pipe.network.post(**{"from": {"id": "29:other", "aadObjectId": OTHER}}, channelData=source(CHANNEL), attachments=[{"contentType": "unknown"}]))
    assert await pipe.letter(status="dropped", answer="ignored") == {"id": "41", "writer": OTHER, "place": TEAM, "written_at": 978307200, "manifest": {"text": ""}}
    assert await task == 200
    assert not pipe.network.sent


@pytest.mark.parametrize("joined", [True, False])
async def test_recheck_before_next_post(pipe: Pipe, joined: bool) -> None:
    event = {"type": "conversationUpdate", "channelData": {"eventType": "teamMemberAdded", "team": {"id": GENERAL}}}
    assert await pipe.network.post(**event) == 200
    assert (await pipe.live())["id"] == "41"
    pipe.network.members.append(OTHER)
    assert await pipe.network.post(type="conversationUpdate", channelData=source(team=OTHER) | {"eventType": "teamMemberAdded"}) == 200
    stranger = {"id": "42", "from": {"id": "29:other", "aadObjectId": OTHER}}
    assert await pipe.network.post(**(event if joined else stranger)) == 503
    frame = await pipe.next()
    assert frame["call"] == "problem"
    assert frame["data"] == {"code": "channel", "detail": "Use a private team where you are the only member."}
    assert await pipe.network.post(id="43") == 503


async def test_threads_both_ways(pipe: Pipe) -> None:
    channel = (await pipe.entry(ADD))["topic_id"]
    await pipe.entry(MESSAGE | {"topic": "one"})
    await pipe.entry(MESSAGE | {"topic": "one", "message": "1"})
    await pipe.entry(MESSAGE | {"topic": "one"})
    await pipe.restart()
    for root, answers in [("1", "2"), ("44", None), ("3", "3")]:
        letter = await pipe.live(id="6" + root, channelData=source(channel, root), replyToId=root)
        assert letter["topic"] == "one"
        assert letter.get("answers") == answers
        assert "forwarded" not in letter
    await pipe.restart()
    await pipe.entry(MESSAGE | {"topic": "one", "message": "644"})
    assert f"{channel};messageid=44/" in pipe.network.sent[-1][0]


@pytest.mark.parametrize(
    ("fields", "answer"),
    [
        ({"text": None, "attachments": []}, "Send plain text without attachments."),
        ({"text": "<at>Bot</at>", "entities": [MENTION], "attachments": []}, "Send plain text without attachments."),
        ({"attachments": html('<img alt="123 456">')}, "Send plain text without attachments."),
        ({"attachments": html("123 456") + html("<img>")}, "Send plain text without attachments."),
        ({"attachments": [IMAGE]}, "Send plain text without attachments."),
        ({"attachments": [IMAGE, *html("123 456")]}, "Send plain text without attachments."),
        ({"attachments": [IMAGE, *html(WINK), *html(WINK)]}, "Send plain text without attachments."),
        ({"attachments": [IMAGE, IMAGE, *html(WINK)]}, "Send plain text without attachments."),
        ({"attachments": [IMAGE, *html(WINK + '<img itemtype="http://schema.skype.com/AMSImage" alt="image">')]}, "Send plain text without attachments."),
        ({"text": "", "attachments": [IMAGE, *html('<img alt="example (GIF Image)">')]}, "Send plain text without attachments."),
        ({"attachments": [{"contentType": "file"}]}, "Send plain text without attachments."),
        ({"channelData": source(CHANNEL, "9")}, "Nobody reads this topic."),
    ],
)
async def test_refusal_once_in_thread(pipe: Pipe, fields: dict, answer: str) -> None:
    for _ in range(2):
        assert await pipe.network.post(**({"channelData": source(root="9")} | fields)) == 200
    assert pipe.frames.empty()
    [(url, body)] = pipe.network.sent
    assert ";messageid=9/" in url
    assert body["text"] == answer
    assert body["textFormat"] == "markdown"


@pytest.mark.parametrize("status", ["accepted", "dropped"])
async def test_rate_retries_same_letter_and_answers_once(pipe: Pipe, monkeypatch: pytest.MonkeyPatch, status: str) -> None:
    pause = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pause)
    task = asyncio.create_task(pipe.network.post())
    frame = await pipe.next()
    pipe.feed(id=frame["id"], error={"code": "rate"})
    assert await pipe.letter(status=status, answer="Please try again.") == frame["data"]
    pause.assert_awaited_once_with(1)
    assert await task == 200
    assert await pipe.network.post() == 200
    [(url, body)] = pipe.network.sent
    assert ";messageid=41/" in url
    assert body["text"] == "Please try again."


def past(number: int, **extra: Any) -> dict:
    stamp = datetime.fromtimestamp(NOW + number, UTC).isoformat()
    return {"id": str(number), "createdDateTime": stamp, "messageType": "message", "from": {"user": {"id": OWNER}}, "body": {"contentType": "html", "content": "<p>Hello<br>again</p>"}} | extra


MAIN = GENERAL + "/messages"
GRAPH = f"https://graph.microsoft.com/v1.0/teams/{TEAM}/channels/"


async def test_old_threads_all_pages_before_live(pipe: Pipe) -> None:
    net = pipe.network
    channel = (await pipe.entry(ADD))["topic_id"]
    assert not net.reads
    replies = MAIN + "/8/replies"
    net.history = {
        MAIN: {"value": [past(-90, id="8", replies=[past(-50)], **{"replies@odata.nextLink": GRAPH + replies})], "@odata.nextLink": GRAPH + MAIN + "/more"},
        MAIN + "/more": {"value": [past(10, replies=[past(13, replyToId="10")]), past(-10), past(14, messageType="systemEventMessage"), past(16, **{"from": {"application": {"id": CLIENT}}})]},
        replies: {"value": [], "@odata.nextLink": GRAPH + replies + "/more"},
        replies + "/more": {"value": [past(11, replyToId="8")]},
        channel + "/messages": {"value": [past(12, body={"contentType": "html", "content": "<blockquote>quoted</blockquote>"})]},
    }
    await pipe.restart()
    live = asyncio.create_task(net.post(id="20"))
    letters = [await pipe.letter() for _ in range(5)]
    assert [item["id"] for item in letters] == ["10", "11", "12", "13", "20"]
    assert letters[0]["manifest"]["text"] == "Hello\nagain"
    assert letters[2]["topic"] == "one"
    assert letters[2]["forwarded"]
    assert await live == 200
    await pipe.entry(MESSAGE | {"message": "11"})
    assert ";messageid=8/" in net.sent[-1][0]


async def test_ready_coalesces_and_live_copy_is_not_repeated(pipe: Pipe) -> None:
    net = pipe.network
    await pipe.live()
    net.history[MAIN] = {"value": [past(41), past(42)]}
    for _ in range(3):
        net.handlers["ready"](None)
    assert (await pipe.letter())["id"] == "42"
    assert await net.post(id="42") == 200
    assert net.reads == [MAIN]
    net.handlers["disconnected"](SimpleNamespace(terminal=False))
    net.handlers["ready"](None)
    await asyncio.to_thread(eventually, lambda: len(net.reads) == 2, "second history check", timeout=4)
    assert await net.post(id="42") == 200
    assert pipe.frames.empty()


async def test_empty_check_stops_after_one_old_page(pipe: Pipe) -> None:
    pipe.network.history[MAIN] = {"value": [past(-10)], "@odata.nextLink": GRAPH + MAIN + "/older"}
    await pipe.restart()
    await asyncio.to_thread(eventually, lambda: pipe.network.reads, "history", timeout=4)
    assert pipe.network.reads == [MAIN]
    assert pipe.frames.empty()


@pytest.mark.parametrize(("status", "code"), [(503, "connection"), (403, "channel")])
async def test_history_problem_stops_reading(pipe: Pipe, status: int, code: str) -> None:
    pipe.network.history[MAIN] = status
    await pipe.restart()
    frame = await pipe.next()
    assert frame["call"] == "problem"
    assert frame["data"]["code"] == code
    assert await pipe.network.post() == 503


async def test_renewal_rechecks_membership(pipe: Pipe) -> None:
    pipe.network.members.append(OTHER)
    pipe.network.handlers["ready"](None)
    frame = await pipe.next()
    assert frame["call"] == "problem"
    assert frame["data"]["code"] == "channel"


async def test_lost_during_letter(pipe: Pipe) -> None:
    task = asyncio.create_task(pipe.network.post())
    frame = await pipe.next()
    pipe.network.handlers["disconnected"](SimpleNamespace(terminal=True, error=None))
    assert (await pipe.next())["call"] == "problem"
    pipe.feed(id=frame["id"], result={"status": "accepted"})
    assert await task == 503
    assert await pipe.network.post(id="42") == 503


async def test_crash_after_post_accepts_through_service(pipe: Pipe) -> None:
    caps = Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=frozenset({"topics"}))
    config = Channel(id="fern", name="Fern", mode="topics", writer=OWNER, place=TEAM, capabilities=caps, binding=TEST_BINDING)
    with open_test_post(pipe.folder, session_exists=lambda _: True, clock=lambda: 1) as mail:
        set_test_channel(mail, config)
        set_test_topic(mail, "fern", Topic(id=None, name="Talk", purpose="talk", guardians=frozenset({"stone"})))
        inbox = SkillInbox(mail.channel, config, pipe.folder)
        item = past(41)
        task = asyncio.create_task(pipe.network.post(timestamp=item["createdDateTime"]))
        first = await pipe.next()
        receipt = inbox.bring(first["data"], [], [])
        assert receipt.status == "accepted"
        # Stop the write after Post's answer, then restart with the last intact state.
        path = pipe.folder / "state.json"
        saved = path.read_bytes()
        path.unlink()
        path.mkdir()
        pipe.feed(id=first["id"], result=receipt.model_dump(exclude_none=True))
        assert (await pipe.next())["call"] == "problem"
        assert await task == 503
        path.rmdir()
        path.write_bytes(saved)
        pipe.network.history[MAIN] = {"value": [item, past(42)]}
        await pipe.restart()
        for expected in ("dropped", "accepted"):
            frame = await pipe.next()
            receipt = inbox.bring(frame["data"], [], [])
            assert receipt.status == expected
            if expected == "dropped":
                assert receipt.answer
            pipe.feed(id=frame["id"], result=receipt.model_dump(exclude_none=True))
        assert await pipe.network.post(type="conversationUpdate") == 200
        assert not pipe.network.sent
        assert json.loads(saved)["brought"][f"{GENERAL}/41"] is False
        assert json.loads(path.read_bytes())["brought"][f"{GENERAL}/41"] is True
        await pipe.restart()
        assert await pipe.network.post(id="42") == 200
        assert pipe.frames.empty()
        assert len(mail.inbox.envelopes()) == 2


async def test_history_mention_emoji_and_edit(pipe: Pipe) -> None:
    path = pipe.folder / "state.json"
    state = json.loads(path.read_bytes())
    state.pop("edits", None)
    state["brought"][f"{GENERAL}/40/edit"] = True
    path.write_text(json.dumps(state))
    mention = {"id": 0, "mentioned": {"application": {"id": CLIENT}}, "mentionText": "Bot"}
    body = {"contentType": "html", "content": '<p><at id="0">Bot</at> Hi <emoji alt="🚀"></emoji></p>'}
    edit = past(-1000, id="40", lastEditedDateTime=past(12)["createdDateTime"])
    pipe.network.history[MAIN] = {"value": [edit, past(10, body=body, mentions=[mention]), past(-1000, id="39")]}
    await pipe.restart()
    letter = await pipe.letter()
    assert letter["manifest"]["text"] == "Hi 🚀"
    assert "forwarded" not in letter
    correction = await pipe.letter()
    assert correction["edits"] == "40"
    assert correction["written_at"] == NOW + 12
    assert correction["manifest"]["text"] == "Hello\nagain"
    assert "forwarded" not in correction
    assert await pipe.network.post(type="conversationUpdate") == 200
    assert pipe.frames.empty()


@pytest.mark.parametrize(("text", "attachments"), [("Hold", []), ("Go", [IMAGE]), ("", [])])
async def test_edit_ends_order_through_service(pipe: Pipe, text: str, attachments: list) -> None:
    caps = Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text", "emojis"}), modes=frozenset({"topics"}))
    config = Channel(id="fern", name="Fern", mode="topics", writer=OWNER, place=TEAM, capabilities=caps, binding=TEST_BINDING)
    reader = Reader("stone", "session", "chat")
    clock = Clock()
    with open_test_post(pipe.folder, session_exists=lambda _: True, clock=clock) as mail:
        set_test_channel(mail, config)
        set_test_topic(mail, "fern", Topic(id=None, name="Talk", purpose="talk", guardians=frozenset({"stone"})))
        [topic] = mail.topics.topic_statuses("fern")
        mail.orders.allow("fern", None, topic.revision)
        clock.now = NOW + 20
        inbox = SkillInbox(mail.channel, config, pipe.folder)
        post = await pipe.live(text="Go", attachments=[], channelData=source(root="9"), timestamp=past(10)["createdDateTime"])
        original = inbox.bring(post, [], []).letter_id
        assert original
        mail.letters.take(reader, original)
        assert mail.orders.check(reader, original, None).allowed

        edit = await pipe.live(type="messageUpdate", text=text, attachments=attachments, channelData=source(root="9"), timestamp=past(15)["createdDateTime"])
        assert edit["id"] != edit["edits"] == "41"
        assert edit["written_at"] == NOW + 15
        replacement = inbox.bring(edit, [], []).letter_id
        assert replacement
        assert not mail.orders.check(reader, original, None).allowed
        mail.letters.take(reader, replacement)
        if attachments or not text:
            assert edit["informational"]
            assert not mail.orders.check(reader, replacement, None).allowed
            assert pipe.network.sent[0][1]["text"] == "Send plain text without attachments."
            return
        assert edit["manifest"]["text"] == text
        assert mail.orders.check(reader, replacement, None).allowed
        mail.letters.react(reader, replacement, "👍")
        submit(mail, reader, "reply", reply_to=replacement)
        await pipe.restart()
        for entry in mail.queue.pending("fern"):
            if entry.kind in ("message", "reaction"):
                assert entry.message == "41"
                await pipe.entry(entry.model_dump() | {"text": "OK"})
        assert [url.split("/activities")[1] for url, _ in pipe.network.sent] == ["/41/reactions/like", ""]
        assert all(";messageid=9/" in url for url, _ in pipe.network.sent)


async def test_two_live_edits_in_topic(pipe: Pipe) -> None:
    channel = (await pipe.entry(ADD))["topic_id"]
    first = await pipe.live(type="messageUpdate", channelData=source(channel))
    second = await pipe.live(type="messageUpdate", channelData=source(channel), text="> Wait", attachments=[])
    assert first["topic"] == second["topic"] == "one"
    assert first["edits"] == second["edits"] == "41"
    assert first["id"] != second["id"]
    assert "forwarded" not in first
    assert second["forwarded"]
    assert await pipe.network.post(type="messageUpdate", channelData=source(channel)) == 200


async def test_history_copy_of_live_edit(pipe: Pipe) -> None:
    await pipe.live(type="messageUpdate", timestamp=past(8)["createdDateTime"])
    copy = past(1, id="41", lastEditedDateTime=past(13)["createdDateTime"], body={"contentType": "text", "content": "123 456"})
    pipe.network.history[MAIN] = {"value": [copy, past(42)]}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "42"

    quoted = copy | {"body": {"contentType": "html", "content": "<blockquote>123 456</blockquote>"}}
    pipe.network.history[MAIN] = {"value": [quoted]}
    await pipe.restart()
    assert (await pipe.letter())["forwarded"]

    change = copy | {"lastEditedDateTime": past(15)["createdDateTime"], "body": {"contentType": "text", "content": "Stop"}}
    pipe.network.history[MAIN] = {"value": [change]}
    await pipe.restart()
    assert (await pipe.letter())["manifest"]["text"] == "Stop"
    late = await pipe.live(type="messageUpdate", text="Wait", attachments=[], timestamp=past(9)["createdDateTime"])
    assert late["informational"]
    assert not pipe.network.sent


@pytest.mark.parametrize("case", ["correction", "answered", "unanswered"])
async def test_edit_after_restart_through_service(pipe: Pipe, case: str) -> None:
    caps = Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=frozenset({"topics"}))
    config = Channel(id="fern", name="Fern", mode="topics", writer=OWNER, place=TEAM, capabilities=caps, binding=TEST_BINDING)
    reader = Reader("stone", "session", "chat")
    clock = Clock()
    with open_test_post(pipe.folder, session_exists=lambda _: True, clock=clock) as mail:
        set_test_channel(mail, config)
        set_test_topic(mail, "fern", Topic(id=None, name="Talk", purpose="talk", guardians=frozenset({"stone"})))
        [topic] = mail.topics.topic_statuses("fern")
        mail.orders.allow("fern", None, topic.revision)
        clock.now = NOW + 30
        inbox = SkillInbox(mail.channel, config, pipe.folder)
        if case == "correction":
            hold = await pipe.live(type="messageUpdate", text="Hold", attachments=[], timestamp=past(5)["createdDateTime"])
            assert inbox.bring(hold, [], []).status == "accepted"

        task = asyncio.create_task(pipe.network.post(type="messageUpdate", text="Go", attachments=[], timestamp=past(15)["createdDateTime"]))
        frame = await pipe.next()
        receipt = inbox.bring(frame["data"], [], [])
        order = receipt.letter_id
        assert order
        mail.letters.take(reader, order)
        assert mail.orders.check(reader, order, None).allowed
        if case == "answered":
            pipe.feed(id=frame["id"], result=receipt.model_dump(exclude_none=True))
            assert await task == 200
        else:
            # Post accepted the edit, but the reader never received its answer.
            await pipe.restart()
            assert await task == 503
            assert await pipe.network.post(type="conversationUpdate") == 200

        if case != "correction":
            mail.letters.finish(reader, order)
            late = await pipe.live(type="messageUpdate", text="Wait", attachments=[], timestamp=past(10)["createdDateTime"])
            assert inbox.bring(late, [], []).status == "accepted"

        text = "Hold" if case == "correction" else "Go"
        item = past(1, id="41", lastEditedDateTime=past(18)["createdDateTime"], body={"contentType": "text", "content": text})
        pipe.network.history[MAIN] = {"value": [item, past(42)]}
        await pipe.restart()
        if case == "correction":
            correction = await pipe.letter()
            assert correction["manifest"]["text"] == "Hold"
            assert inbox.bring(correction, [], []).status == "accepted"
            assert not mail.orders.check(reader, order, None).allowed
        elif case == "unanswered":
            retry = await pipe.letter()
            assert retry == frame["data"]
            assert inbox.bring(retry, [], []).letter_id == order
        assert (await pipe.letter())["id"] == "42"
        if case != "correction":
            [waiting] = mail.inbox.envelopes()
            assert waiting.authority == "information"


async def test_history_revoked_key(pipe: Pipe, monkeypatch: pytest.MonkeyPatch) -> None:
    later = time.time() + 4000
    monkeypatch.setattr(time, "time", lambda: later)
    pipe.network.denied = True
    pipe.network.handlers["ready"](None)
    assert (await pipe.next())["data"] == {"code": "key", "detail": ""}


async def test_renewal_during_history_checks_again_before_live(pipe: Pipe) -> None:
    net = pipe.network
    net.history[MAIN] = {"value": [past(15)]}
    await pipe.restart()
    first = await pipe.next()
    assert first["data"]["id"] == "15"
    net.history[MAIN] = {"value": [past(16)]}
    net.handlers["ready"](None)
    net.handlers["ready"](None)
    live = asyncio.create_task(net.post(id="17"))
    pipe.feed(id=first["id"], result={"status": "accepted"})
    assert [(await pipe.letter())["id"] for _ in range(2)] == ["16", "17"]
    assert await live == 200
    assert net.reads == [MAIN, MAIN]


@pytest.mark.parametrize("fields", [{"timestamp": None}, {"timestamp": "invalid"}, *[{"channelData": source() | {field: None}} for field in ("team", "channel")]])
async def test_unreadable_activity_does_not_block_live(pipe: Pipe, fields: dict) -> None:
    assert await pipe.network.post(**fields) == 200
    assert (await pipe.live())["id"] == "41"


@pytest.mark.parametrize("status", [400, 403, 404, 429, 500])
async def test_unreadable_topic_keeps_its_time_and_others_continue(pipe: Pipe, status: int) -> None:
    net = pipe.network
    channel = (await pipe.entry(ADD))["topic_id"]
    other = (await pipe.entry(ADD | {"topic": "two"}))["topic_id"]
    net.now += 900
    net.history = {MAIN: {"value": [past(20)]}, channel + "/messages": status, other + "/messages": {"value": [past(40)]}}
    await pipe.restart()
    assert [(await pipe.letter())["id"] for _ in range(2)] == ["20", "40"]
    assert await net.post(type="conversationUpdate") == 200
    net.history[channel + "/messages"] = {"value": [past(30)]}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "30"


async def test_topic_unauthorized_stops_reading(pipe: Pipe) -> None:
    channel = (await pipe.entry(ADD))["topic_id"]
    pipe.network.history[channel + "/messages"] = 401
    await pipe.restart()
    assert (await pipe.next())["call"] == "problem"
    assert await pipe.network.post() == 503


@pytest.mark.parametrize(
    "bad",
    [
        {"body": 12},
        {"body": {"content": 12}},
        {"createdDateTime": None},
        {"createdDateTime": "bad"},
        {"id": []},
        {"from": {"user": []}},
        {"body": 12, "replies": 12},
        {"body": 12, "replies@odata.nextLink": 12},
    ],
)
async def test_bad_history_item_does_not_hide_later_pages(pipe: Pipe, bad: dict) -> None:
    pipe.network.history = {MAIN: {"value": [past(20, **bad)], "@odata.nextLink": GRAPH + MAIN + "/more"}, MAIN + "/more": {"value": [past(10)]}}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "10"
    assert await pipe.network.post(type="conversationUpdate") == 200


@pytest.mark.parametrize(
    ("markup", "fields", "expected", "information"),
    [
        ("<p>Yes</p>", {"subject": "Ready?"}, "Ready?\nYes", False),
        *[("Hi", {field: None}, "Hi", False) for field in ("mentions", "attachments", "replies")],
        ("Hi", {"mentions": [{"mentioned": None}]}, "Hi", True),
        ("Hi", {"mentions": [{"id": 1, "mentioned": None}]}, "Hi", True),
        ('<img alt="🚀" itemtype="http://schema.skype.com/Emoji">', {}, "🚀", False),
        ("<ol><li>one</li><li>two</li></ol>three", {}, "one\ntwo\nthree", False),
        ("<h6>A</h6>B<hr>C<sub>d</sub><sup>e</sup><codeblock>f</codeblock>g", {}, "A\nB\nCde\nf\ng", False),
        ("Hi", {"attachments": [{"contentType": "forwardedMessageReference"}]}, "Hi", True),
        *[(f"<{tag}>Hi</{tag}>", {}, "Hi", True) for tag in ("customemoji", "table", "blockquote", "attachment", "unknown")],
    ],
)
async def test_history_words(pipe: Pipe, markup: str, fields: dict, expected: str, information: bool) -> None:
    pipe.network.history[MAIN] = {"value": [past(10, body={"contentType": "html", "content": markup}, **fields)]}
    await pipe.restart()
    letter = await pipe.letter()
    assert letter["manifest"]["text"] == expected
    assert letter.get("forwarded", False) is information


@pytest.mark.parametrize("markup", ['Look <img alt="Approve" itemtype="http://schema.skype.com/Giphy">', "<img>", "<p></p>", None])
async def test_history_asks_for_text(pipe: Pipe, markup: str | None) -> None:
    pipe.network.history[MAIN] = {"value": [past(10, body={"contentType": "html", "content": markup}, attachments=[]), past(11)]}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "11"
    assert [body["text"] for _, body in pipe.network.sent] == ["Send plain text without attachments."]


async def test_refusal_keeps_reply_address_and_changed_forgets_only_this_thread(pipe: Pipe) -> None:
    await pipe.entry(MESSAGE)
    await pipe.entry(MESSAGE)
    assert await pipe.network.post(attachments=[IMAGE], channelData=source(root="1")) == 200
    for number, root, status, expected in [("10", "1", "changed", "1"), ("11", "1", "accepted", None), ("12", "2", "accepted", "2")]:
        task = asyncio.create_task(pipe.network.post(id=number, channelData=source(root=root)))
        assert (await pipe.letter(status=status)).get("answers") == expected
        assert await task == 200


async def test_newer_question_is_not_an_answer_target(pipe: Pipe) -> None:
    await pipe.entry(MESSAGE)
    for _ in range(9):
        await pipe.entry(MESSAGE | {"message": "1"})
    for kind in ("message", "messageUpdate"):
        assert "answers" not in await pipe.live(id="9", type=kind, channelData=source(root="1"))


@pytest.mark.parametrize(("suffix", "reply"), [(";messageid=1", "opaque"), (";messageid=1", None), ("", "1")])
async def test_thread_without_reply_chain(pipe: Pipe, suffix: str, reply: str | None) -> None:
    await pipe.entry(MESSAGE)
    chat = {"conversationType": "channel", "id": GENERAL + suffix, "tenantId": TENANT}
    letter = await pipe.live(conversation=chat, channelData={"team": {"id": GENERAL}, "channel": {"id": GENERAL}}, replyToId=reply)
    assert letter["answers"] == "1"


@pytest.mark.parametrize("skew", [0, 300])
async def test_server_time_and_ten_minutes_for_late_posts(unopened: Pipe, monkeypatch: pytest.MonkeyPatch, skew: int) -> None:
    pipe = unopened
    net = pipe.network
    monkeypatch.setattr(time, "time", lambda: net.now + skew)
    await pipe.open()
    net.now += 900
    net.history[MAIN] = {"value": [past(10), past(905)]}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "10"
    assert (await pipe.letter())["id"] == "905"
    assert await net.post(type="conversationUpdate") == 200
    net.history[MAIN] = {"value": [past(906), past(905), past(300), past(299)]}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "300"
    assert (await pipe.letter())["id"] == "906"
    assert await net.post(type="conversationUpdate") == 200


async def test_overlap_excludes_pairing_and_posts_before_reuse(pipe: Pipe) -> None:
    net = pipe.network
    channel = (await pipe.entry(ADD))["topic_id"]
    await pipe.entry(ADD | {"command": "topic_delete"})
    net.now += 60
    assert (await pipe.entry(ADD | {"topic": "two"}))["topic_id"] == channel
    net.history = {MAIN: {"value": [past(0, id="5")]}, channel + "/messages": {"value": [past(59), past(61)]}}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "61"
    assert await net.post(type="conversationUpdate") == 200
    await pipe.restart()
    assert await net.post(type="conversationUpdate") == 200
