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
from post_fixtures import (
    TEST_BINDING,
    open_test_post,
    set_test_channel,
    set_test_topic,
)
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
async def pipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Pipe]:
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


async def test_pair_with_hidden_fields_from_connect_page(pipe: Pipe) -> None:
    fields = SkillLibrary().kinds()["teams"].fields
    assert list(fields) == ["client_id", "tenant_id", "client_secret"]
    assert all(field.required and field.write_only for field in fields.values())
    await pipe.pair()
    await pipe.network.post()
    assert (await pipe.next())["result"]["account"] == hashlib.sha256(CLIENT.encode()).hexdigest()


async def test_options_sign_in_without_socket_or_prompts(pipe: Pipe) -> None:
    pipe.feed(id=1, call="pair", data={"options": {}, "secrets": pipe.keys, "expected_account": "another-bot"})
    assert await pipe.next() == {"id": 1, "result": {"account": hashlib.sha256(CLIENT.encode()).hexdigest()}}
    assert pipe.network.logins == 1
    assert pipe.network.status == "idle"


@pytest.mark.parametrize(("field", "value"), [("client_id", "invalid"), ("tenant_id", "invalid"), ("client_secret", " "), ("client_secret", "a\nb")])
async def test_invalid_value_stops_before_sign_in(pipe: Pipe, field: str, value: str) -> None:
    pipe.feed(id=1, call="pair", data={"options": {}, "secrets": pipe.keys | {field: value}})
    assert (await pipe.next())["error"]["code"] == "key"
    assert pipe.network.logins == 0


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
    await refused(attachments=[IMAGE, *html("123 456" + WINK)])
    await refused(attachments=html("123 456" + WINK))
    for markup in ("<blockquote>123 456</blockquote>", "<p>654321</p>"):
        await refused(attachments=html(markup))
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


async def test_pair_wakes_on_disconnect(pipe: Pipe) -> None:
    await pipe.pair()
    pipe.network.handlers["disconnected"](SimpleNamespace(terminal=True, error=None))
    assert (await pipe.next())["error"]["code"] == "connection"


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


@pytest.mark.parametrize("extra", [{}, {"expected_account": "paired-bot"}])
async def test_pair_refused_secret_never_shows_code(pipe: Pipe, extra: dict) -> None:
    pipe.network.denied = True
    pipe.feed(id=1, call="pair", data={"options": {}, "secrets": pipe.keys} | extra)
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
    first = asyncio.create_task(pipe.network.post())
    frame = await pipe.next()
    assert frame["call"] == "letter"
    second = asyncio.create_task(pipe.network.post(id="42"))
    assert (await pipe.entry(MESSAGE))["status"] == "arrived"
    assert not first.done()
    assert not second.done()
    pipe.feed(id=frame["id"], result={"status": "accepted"})
    assert await first == 200
    assert (await pipe.letter())["id"] == "42"
    assert await second == 200


@pytest.mark.parametrize("operation", ["login", "connect", "send", "history"])
async def test_eof_cancels_provider_work(pipe: Pipe, operation: str) -> None:
    pipe.network.block = operation
    if operation == "history":
        await pipe.open()
        await pipe.restart()
    elif operation == "send":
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


async def test_long_markdown_stays_in_one_thread(pipe: Pipe) -> None:
    await pipe.open()
    pieces = ["**bold** & " * 900 + "\n\n", "🚀" * 14000 + "\n", "x" * 15000]
    text = "".join(pieces) + "\n\n"
    assert await pipe.entry(MESSAGE | {"text": text}) == {"status": "arrived", "message_ids": ["1", "2", "3"]}
    first, *rest = pipe.network.sent
    assert ";" not in first[0]
    assert all(";messageid=1/" in url for url, _ in rest)
    assert all(body["textFormat"] == "markdown" for _, body in pipe.network.sent)
    assert [body["text"] for _, body in pipe.network.sent] == pieces


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("**One**\nTwo\n\nThree", "**One**\n\nTwo\n\nThree"),
        *[("Intro\n" + block, "Intro\n\n" + block) for block in ("- a\n- b", "1. a\n2. b", "| a |\n| - |\n| b |", "> a\n> b", "```py\na < b\n&amp;\n```")],
        ("<b> & &lt; &#60; &#x3c; `<b> &lt;`", "&lt;b> & &amp;lt; &amp;#60; &amp;#x3c; `<b> &lt;`"),
    ],
)
async def test_markdown_layout(pipe: Pipe, text: str, expected: str) -> None:
    await pipe.open()
    await pipe.entry(MESSAGE | {"text": text})
    [(_, body)] = pipe.network.sent
    assert body["text"] == expected
    assert body["textFormat"] == "markdown"


@pytest.mark.parametrize(("unit", "rendered"), [("<", "&lt;"), ("&amp;", "&amp;amp;"), ("`" + "<" * 4000 + " a`", None)])
async def test_markdown_piece_limit(pipe: Pipe, unit: str, rendered: str | None) -> None:
    await pipe.open()
    count = 16000 // len(unit) + 1
    await pipe.entry(MESSAGE | {"text": unit * count})
    parts = [body["text"] for _, body in pipe.network.sent]
    assert all(len(part) <= 15000 for part in parts)
    assert "".join(parts) == (rendered or unit) * count


@pytest.mark.parametrize("length", [100, 31000])
async def test_code_block_across_pieces(pipe: Pipe, length: int) -> None:
    await pipe.open()
    intro = "<" * 3740
    code = "a < b\n" + "x" * length
    await pipe.entry(MESSAGE | {"text": intro + "\n```py\n" + code + "\n```"})
    first, *blocks = [body["text"] for _, body in pipe.network.sent]
    assert first.rstrip() == "&lt;" * 3740
    assert len(first) <= 15000
    assert len(blocks) == (1 if length == 100 else 3)
    assert all(len(block) <= 15000 and block.startswith("```py\n") and block.endswith("\n```") for block in blocks)
    assert "".join(block[6:-4] for block in blocks) == code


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
    (pipe.folder / "state.json").unlink(missing_ok=True)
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
    ],
)
async def test_live_matches_history(pipe: Pipe, text: str | None, markup: str, images: list[dict], expected: str) -> None:
    await pipe.open()
    mentions = [MENTION] if "<at" in markup else []
    attachments = images + html(markup) if text is None else html(markup) + images
    task = asyncio.create_task(pipe.network.post(text=text, attachments=attachments, entities=mentions))
    await asyncio.to_thread(eventually, lambda: task.done() or not pipe.frames.empty(), "live response", timeout=4)
    assert not pipe.network.sent
    live = await pipe.letter()
    assert await task == 200
    history = [{"id": 0, "mentioned": {"application": {"id": CLIENT}}}] if mentions else []
    pipe.network.history[MAIN] = {"value": [past(10, body={"contentType": "html", "content": markup}, mentions=history)]}
    await pipe.restart()
    old = await pipe.letter()
    assert live["manifest"]["text"] == old["manifest"]["text"] == expected
    assert "forwarded" not in live
    assert "forwarded" not in old


@pytest.mark.parametrize(
    ("text", "attachments", "entities", "expected", "information"),
    [
        ("ab", html("a<br>b") * 2, [], "ab", False),
        ("ab", html("a<br>b") + html("other"), [], "ab", True),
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
    ],
)
async def test_live_copy_origin(pipe: Pipe, text: str, attachments: list[dict], entities: list[dict], expected: str, information: bool) -> None:
    await pipe.open()
    task = asyncio.create_task(pipe.network.post(text=text, attachments=attachments, entities=entities))
    letter = await pipe.letter()
    assert letter["manifest"]["text"] == expected
    assert letter.get("forwarded", False) is information
    assert await task == 200


@pytest.mark.parametrize(
    ("text", "markup", "fields", "forwarded"),
    [
        ("Hello", "<p><strong>Hello</strong></p>", {"phone": {"extra": 1}}, False),
        ("<at>Bot</at> Hello", '<p><at id="0">Bot</at> Hello</p>', {"entities": [MENTION]}, False),
        ("a\nb\nc", "<p>a<br>b</p><p>c</p>", {}, False),
        ("Hi 🚀", '<p>Hi <emoji alt="🚀"></emoji></p>', {}, False),
        ("Hi 🚀", '<p>Hi <img alt="🚀" itemtype="http://schema.skype.com/Emoji"></p>', {}, False),
        ("https://example.invalid", '<a href="https://example.invalid">https://example.invalid</a>', {}, False),
        ("Hello", "<blockquote>Hello</blockquote>", {}, True),
        ("> Hello", "&gt; Hello", {}, True),
        ("Hello", "Hello", {"forwarded": True}, True),
        ("Hello", "Hello", {"entities": [{"type": "something"}]}, True),
        ("Hello", "Hello", {"channelData": source() | {"onBehalfOf": [{"id": OTHER}]}}, True),
        ("Hello", "Help", {}, True),
        ("Hello", "Help" + WINK, {}, True),
        ("ab", "<customemoji>a</customemoji>b", {}, True),
        ("Hello", "Hello", {"entities": [MENTION | {"mentioned": None}]}, True),
        ("Hello", "Hello", {"from": {"aadObjectId": OWNER}}, True),
        ("Hello", "Hello", {"recipient": None}, True),
        ("Hello", "Hello", {"channelData": source() | {"tenant": None}}, False),
        ("Hello", "Hello", {"channelData": source() | {"replyChain": None}}, False),
        ("Hello", "Hello", {"from": {"id": "other", "aadObjectId": OWNER}}, True),
    ],
)
async def test_live_words(pipe: Pipe, text: str, markup: str, fields: dict, forwarded: bool) -> None:
    await pipe.open()
    task = asyncio.create_task(pipe.network.post(text=text, attachments=html(markup), **fields))
    data = await pipe.letter()
    expected = {"id": "41", "writer": OWNER, "place": TEAM, "written_at": 978307200, "manifest": {"text": text.removeprefix("<at>Bot</at> ")}}
    assert data == (expected | {"forwarded": True} if forwarded else expected)
    assert await task == 200
    assert "Hello" not in (pipe.folder / "state.json").read_text()


async def test_pair_refuses_uncertain_origin(pipe: Pipe) -> None:
    await pipe.pair()
    await pipe.network.post(entities=[{"type": "unknown"}])
    assert (await pipe.next()).get("call") == "wait"


async def test_only_people_in_paired_team(pipe: Pipe) -> None:
    await pipe.open()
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
    await pipe.open()
    task = asyncio.create_task(pipe.network.post(**{"from": {"id": "29:other", "aadObjectId": OTHER}}, channelData=source(CHANNEL), attachments=[{"contentType": "unknown"}]))
    assert await pipe.letter(status="dropped", answer="ignored") == {"id": "41", "writer": OTHER, "place": TEAM, "written_at": 978307200, "manifest": {"text": ""}}
    assert await task == 200
    assert not pipe.network.sent


async def test_threads_both_ways(pipe: Pipe) -> None:
    await pipe.open()
    channel = (await pipe.entry(ADD))["topic_id"]
    await pipe.entry(MESSAGE | {"topic": "one"})
    await pipe.entry(MESSAGE | {"topic": "one", "message": "1"})
    await pipe.entry(MESSAGE | {"topic": "one"})
    await pipe.restart()
    for root, answers in [("1", "2"), ("44", None), ("3", "3")]:
        task = asyncio.create_task(pipe.network.post(id="6" + root, channelData=source(channel, root), replyToId=root))
        letter = await pipe.letter()
        assert letter["topic"] == "one"
        assert letter.get("answers") == answers
        assert "forwarded" not in letter
        assert await task == 200
    await pipe.restart()
    await pipe.entry(MESSAGE | {"topic": "one", "message": "644"})
    assert f"{channel};messageid=44/" in pipe.network.sent[-1][0]


@pytest.mark.parametrize(
    ("fields", "answer"),
    [
        ({"type": "messageUpdate"}, "Send it as a new message."),
        ({"text": None, "attachments": []}, "Send plain text without attachments."),
        ({"text": "<at>Bot</at>", "entities": [MENTION], "attachments": []}, "Send plain text without attachments."),
        ({"attachments": html('<img alt="123 456">')}, "Send plain text without attachments."),
        ({"attachments": [IMAGE]}, "Send plain text without attachments."),
        ({"attachments": [IMAGE, *html("123 456")]}, "Send plain text without attachments."),
        ({"attachments": [IMAGE, IMAGE, *html(WINK)]}, "Send plain text without attachments."),
        ({"attachments": [IMAGE, *html(WINK + '<img itemtype="http://schema.skype.com/AMSImage" alt="image">')]}, "Send plain text without attachments."),
        ({"text": "", "attachments": [IMAGE, *html('<img alt="example (GIF Image)">')]}, "Send plain text without attachments."),
        ({"attachments": [{"contentType": "file"}]}, "Send plain text without attachments."),
        ({"channelData": source(CHANNEL, "9")}, "Nobody reads this topic."),
    ],
)
async def test_refusal_once_in_thread(pipe: Pipe, fields: dict, answer: str) -> None:
    await pipe.open()
    if fields.get("type") == "messageUpdate":
        task = asyncio.create_task(pipe.network.post())
        await pipe.letter()
        await task
    for _ in range(2):
        assert await pipe.network.post(**({"channelData": source(root="9")} | fields)) == 200
    assert pipe.frames.empty()
    [(url, body)] = pipe.network.sent
    assert ";messageid=9/" in url
    assert body["text"] == answer
    assert body["textFormat"] == "markdown"


async def test_rate_retries_same_letter_and_answers_once(pipe: Pipe, monkeypatch: pytest.MonkeyPatch) -> None:
    await pipe.open()
    pause = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", pause)
    task = asyncio.create_task(pipe.network.post())
    frame = await pipe.next()
    pipe.feed(id=frame["id"], error={"code": "rate"})
    assert await pipe.letter(answer="Please try again.") == frame["data"]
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
    await pipe.open()
    channel = (await pipe.entry(ADD))["topic_id"]
    assert not net.reads
    replies = MAIN + "/8/replies"
    net.history = {
        MAIN: {"value": [past(-90, id="8", replies=[past(13, replyToId="8")], **{"replies@odata.nextLink": GRAPH + replies})], "@odata.nextLink": GRAPH + MAIN + "/more"},
        MAIN + "/more": {"value": [past(10), past(-10), past(14, messageType="systemEventMessage"), past(16, **{"from": {"application": {"id": CLIENT}}})]},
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
    await pipe.open()
    net = pipe.network
    task = asyncio.create_task(net.post())
    await pipe.letter()
    assert await task == 200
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
    await pipe.open()
    pipe.network.history[MAIN] = {"value": [past(-10)], "@odata.nextLink": GRAPH + MAIN + "/older"}
    await pipe.restart()
    await asyncio.to_thread(eventually, lambda: pipe.network.reads, "history", timeout=4)
    assert pipe.network.reads == [MAIN]
    assert pipe.frames.empty()


@pytest.mark.parametrize(("status", "code"), [(503, "connection"), (403, "channel")])
async def test_history_problem_stops_reading(pipe: Pipe, status: int, code: str) -> None:
    await pipe.open()
    pipe.network.history[MAIN] = status
    await pipe.restart()
    frame = await pipe.next()
    assert frame["call"] == "problem"
    assert frame["data"]["code"] == code
    assert await pipe.network.post() == 503


async def test_renewal_rechecks_membership(pipe: Pipe) -> None:
    await pipe.open()
    pipe.network.members.append(OTHER)
    pipe.network.handlers["ready"](None)
    frame = await pipe.next()
    assert frame["call"] == "problem"
    assert frame["data"]["code"] == "channel"


async def test_lost_during_letter(pipe: Pipe) -> None:
    await pipe.open()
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
        await pipe.open()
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
    await pipe.open()
    mention = {"id": 0, "mentioned": {"application": {"id": CLIENT}}, "mentionText": "Bot"}
    body = {"contentType": "html", "content": '<p><at id="0">Bot</at> Hi <emoji alt="🚀"></emoji></p>'}
    edit = past(-100, id="40", lastEditedDateTime=past(8)["createdDateTime"])
    pipe.network.history[MAIN] = {"value": [past(10, body=body, mentions=[mention]), edit]}
    await pipe.restart()
    letter = await pipe.letter()
    assert letter["manifest"]["text"] == "Hi 🚀"
    assert "forwarded" not in letter
    assert pipe.network.sent[0][1]["text"] == "Send it as a new message."


async def test_deleted_topic_stops_history_and_refuses_live(pipe: Pipe) -> None:
    await pipe.open()
    channel = (await pipe.entry(ADD))["topic_id"]
    await pipe.entry(ADD | {"command": "topic_delete"})
    await pipe.restart()
    assert await pipe.network.post(channelData=source(channel)) == 200
    assert pipe.network.sent[0][1]["text"] == "Nobody reads this topic."
    assert pipe.network.reads == [MAIN]


async def test_missing_channel_does_not_hide_general(pipe: Pipe) -> None:
    await pipe.open()
    channel = (await pipe.entry(ADD))["topic_id"]
    pipe.network.history[channel + "/messages"] = 404
    pipe.network.history[MAIN] = {"value": [past(31)]}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "31"


async def test_history_revoked_key(pipe: Pipe, monkeypatch: pytest.MonkeyPatch) -> None:
    await pipe.open()
    later = time.time() + 4000
    monkeypatch.setattr(time, "time", lambda: later)
    pipe.network.denied = True
    pipe.network.handlers["ready"](None)
    assert (await pipe.next())["data"] == {"code": "key", "detail": ""}


async def test_renewal_during_history_checks_again_before_live(pipe: Pipe) -> None:
    await pipe.open()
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


async def test_cancelled_socket_callback_does_not_drop_waiting_message(pipe: Pipe) -> None:
    await pipe.open()
    first = asyncio.create_task(pipe.network.post())
    frame = await pipe.next()
    queued = asyncio.create_task(pipe.network.post(id="42"))
    await pipe.entry(MESSAGE)
    queued.cancel()
    await asyncio.gather(queued, return_exceptions=True)
    pipe.feed(id=frame["id"], result={"status": "accepted"})
    assert await first == 200
    assert (await pipe.letter())["id"] == "42"


async def test_reply_only_on_continuation_of_old_chain(pipe: Pipe) -> None:
    await pipe.open()
    link = MAIN + "/7/replies"
    pipe.network.history[MAIN] = {"value": [past(-100, id="7", replies=[past(-50)], **{"replies@odata.nextLink": GRAPH + link})]}
    pipe.network.history[link] = {"value": [past(25, replyToId="7")]}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "25"


async def test_pair_refuses_edit_indicated_by_channel(pipe: Pipe) -> None:
    await pipe.pair()
    await pipe.network.post(channelData=source() | {"eventType": "editMessage"})
    assert (await pipe.next()).get("call") == "wait"


async def test_only_bot_mention_removed(pipe: Pipe) -> None:
    await pipe.open()
    task = asyncio.create_task(pipe.network.post(text="<at>Bot</at> Ask <at>Guest</at>", entities=[MENTION, GUEST], attachments=[]))
    data = await pipe.letter()
    assert data["manifest"]["text"] == "Ask <at>Guest</at>"
    assert data["forwarded"]
    assert await task == 200


@pytest.mark.parametrize("fields", [{"timestamp": None}, {"timestamp": "invalid"}, *[{"channelData": source() | {field: None}} for field in ("team", "channel")]])
async def test_unreadable_activity_does_not_block_live(pipe: Pipe, fields: dict) -> None:
    await pipe.open()
    assert await pipe.network.post(**fields) == 200
    task = asyncio.create_task(pipe.network.post())
    assert (await pipe.letter())["id"] == "41"
    assert await task == 200


async def test_refusal_does_not_replace_post_reply_address(pipe: Pipe) -> None:
    await pipe.open()
    await pipe.entry(MESSAGE)
    assert await pipe.network.post(type="messageUpdate", channelData=source(root="1")) == 200
    task = asyncio.create_task(pipe.network.post(id="42", channelData=source(root="1")))
    assert (await pipe.letter())["answers"] == "1"
    assert await task == 200


@pytest.mark.parametrize("kind", ["messageReference", "forwardedMessageReference"])
async def test_referenced_message_is_information(pipe: Pipe, kind: str) -> None:
    await pipe.open()
    task = asyncio.create_task(pipe.network.post(attachments=[{"contentType": kind, "content": "{}"}]))
    assert (await pipe.letter())["forwarded"]
    assert await task == 200


async def test_quoted_after_mention(pipe: Pipe) -> None:
    await pipe.open()
    task = asyncio.create_task(pipe.network.post(text="<at>Bot</at> > hello", entities=[MENTION], attachments=[]))
    assert (await pipe.letter())["forwarded"]
    assert await task == 200


@pytest.mark.parametrize("status", [400, 403, 404, 429, 500])
async def test_unreadable_topic_keeps_its_time_and_others_continue(pipe: Pipe, status: int) -> None:
    net = pipe.network
    await pipe.open()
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
    await pipe.open()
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
    await pipe.open()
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
    await pipe.open()
    pipe.network.history[MAIN] = {"value": [past(10, body={"contentType": "html", "content": markup}, **fields), past(11)]}
    await pipe.restart()
    letter = await pipe.letter()
    assert letter["manifest"]["text"] == expected
    assert letter.get("forwarded", False) is information


@pytest.mark.parametrize("markup", ['Look <img alt="Approve" itemtype="http://schema.skype.com/Giphy">', "<img>", "<p></p>", None])
async def test_history_asks_for_text(pipe: Pipe, markup: str | None) -> None:
    await pipe.open()
    pipe.network.history[MAIN] = {"value": [past(10, body={"contentType": "html", "content": markup}, attachments=[]), past(11)]}
    await pipe.restart()
    assert (await pipe.letter())["id"] == "11"
    assert [body["text"] for _, body in pipe.network.sent] == ["Send plain text without attachments."]


async def test_first_dropped_letter_still_gets_an_answer(pipe: Pipe) -> None:
    await pipe.open()
    task = asyncio.create_task(pipe.network.post())
    await pipe.letter(status="dropped", answer="Try a shorter message.")
    assert await task == 200
    assert [body["text"] for _, body in pipe.network.sent] == ["Try a shorter message."]


async def test_changed_forgets_only_this_thread(pipe: Pipe) -> None:
    await pipe.open()
    await pipe.entry(MESSAGE)
    await pipe.entry(MESSAGE)
    for number, root, status, expected in [("10", "1", "changed", "1"), ("11", "1", "accepted", None), ("12", "2", "accepted", "2")]:
        task = asyncio.create_task(pipe.network.post(id=number, channelData=source(root=root)))
        assert (await pipe.letter(status=status)).get("answers") == expected
        assert await task == 200


@pytest.mark.parametrize(("suffix", "reply"), [(";messageid=1", "opaque"), (";messageid=1", None), ("", "1")])
async def test_thread_without_reply_chain(pipe: Pipe, suffix: str, reply: str | None) -> None:
    await pipe.open()
    await pipe.entry(MESSAGE)
    chat = {"conversationType": "channel", "id": GENERAL + suffix, "tenantId": TENANT}
    task = asyncio.create_task(pipe.network.post(conversation=chat, channelData={"team": {"id": GENERAL}, "channel": {"id": GENERAL}}, replyToId=reply))
    assert (await pipe.letter()).get("answers") == "1"
    assert await task == 200


@pytest.mark.parametrize("skew", [0, 300])
async def test_server_time_and_ten_minutes_for_late_posts(pipe: Pipe, monkeypatch: pytest.MonkeyPatch, skew: int) -> None:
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
    await pipe.open()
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
