import asyncio
import importlib.util
import sys
import hashlib
import io
import json
import logging
import re
import shutil
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from secrets import choice
from string import ascii_letters
from threading import Event
from typing import Any, Literal

import httpx
import pytest
import test_skill_channels
from conftest import REPO
from fastapi.testclient import TestClient
from channel_program_fixture import memory_program
from legion.host._post_client import PostClient
from legion.host._program_data import entry_view
from legion.host._post_notices import PostNotices
from legion.host._program_events import ProgramEvents
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.services.post.channels import (
    Command,
    Entry,
    OutsideMessage,
    OutsideReceipt,
    Result,
    SkillLibrary,
)
from legion.services.post.letters import Manifest, Part
from legion.services.stores import Stores
from post_fixtures import (
    caller,
    dropped_messages,
    mailbox,
    open_test_app,
    open_test_post,
)
from test_skill_channels import (
    BASE,
    Delivery,
    PAIR,
    MemorySafe,
    poll,
    talk,
)
from test_post_topics import Clock
from waiting import eventually

state = test_skill_channels.state
source = REPO / "plugins/legion/skills/legion-telegram/channel"
spec = importlib.util.spec_from_file_location("test_telegram_program", source / "__init__.py")
assert spec is not None
assert spec.loader is not None
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)


pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_refused_emoji_has_a_plain_reason() -> None:
    def respond(raw: bytes) -> None:
        frame = json.loads(raw)
        program.pending[frame["id"]].set_result({"error": {"code": "connection"}})

    program = module.TelegramProgram(asyncio.StreamReader().readline, respond)
    with pytest.raises(module.ChannelError) as error:
        await program.call("emoji", {})
    assert module.error_detail(error.value)["detail"] == "Legion could not accept the emoji."


class Telegram(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.key = str(42) + ":" + "".join(choice(ascii_letters) for _ in range(32))
        self.new_key = ""
        self.calls: list[str] = []
        self.updates: list[dict] = []
        self.sent: list[dict] = []
        self.uploads: list[bytes] = []
        self.faults: deque[int | type[httpx.HTTPError]] = deque()
        self.topics: dict[int, str] = {}
        self.enabled = False
        self.menu: list[dict] = []
        self.waits: list[float] = []
        self.files: dict[str, bytes] = {}
        self.reactions: list[dict] = []
        self.offset = 0
        self.closed = 0
        self.read_faults: deque[int | type[httpx.HTTPError]] = deque()
        self.polls: list[dict] = []
        self.attempts: list[dict] = []
        self.pause_download = False
        self.delay_mode = False
        self.downloading = Event()

    async def wait(self, seconds: float) -> None:
        self.waits.append(seconds)

    async def aclose(self) -> None:
        self.closed += 1

    def add(self, number: int, **data: Any) -> None:
        edited = "edit_date" in data
        update_id = data.pop("update_id", number + 100)
        message = {"message_id": number, "date": 123, "from": {"id": 7, "first_name": "Alex", "username": "alex", "is_bot": False}, "chat": {"id": 9, "type": "private"}, **data}
        self.updates.append({"update_id": update_id, "edited_message" if edited else "message": message})

    @staticmethod
    async def body(request: httpx.Request) -> bytes:
        if "multipart" not in request.headers.get("content-type", ""):
            return await request.aread()
        assert isinstance(request.stream, httpx.AsyncByteStream)
        chunks = [chunk async for chunk in request.stream]
        assert all(len(chunk) <= Delivery.block_bytes for chunk in chunks)
        return b"".join(chunks)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "api.telegram.org"
        assert request.url.scheme == "https"
        method = request.url.path.split("/")[-1]
        if method != "getUpdates":
            self.calls.append(method)
        if request.url.path not in {f"{prefix}{key}/{method}" for key in (self.key, self.new_key) if key for prefix in ("/bot", "/file/bot")}:
            return failure(401)
        body = await self.body(request)
        if method == "sendMessage":
            self.attempts.append(json.loads(body))
        faults = self.read_faults if method == "getUpdates" else self.faults
        if faults and (fault := faults.popleft()):
            if isinstance(fault, int):
                response = failure(fault, str(request.url))
                response.extensions["reason_phrase"] = str(request.url).encode()
                return response
            raise fault(str(request.url))
        if request.method == "GET":
            if self.pause_download:
                self.downloading.set()
                await asyncio.Future()
            return httpx.Response(200, content=self.files[method]) if method in self.files else failure(404)
        data: dict
        if "multipart" in request.headers["content-type"]:
            assert int(request.headers["content-length"]) == len(body)
            self.uploads.append(body)
            data = {key.decode(): int(value) for key, value in re.findall(rb'name="(chat_id|message_thread_id)"\r\n\r\n(-?\d+)', body)}
            if reply := re.search(rb'name="reply_parameters"\r\n\r\n([^\r\n]+)', body):
                data["reply_parameters"] = json.loads(reply[1])
            assert b"caption" not in body
        else:
            data = json.loads(body)
        if method == "getMe":
            return success({"id": 42, "username": "test_bot", "first_name": "Lamp", "is_bot": True})
        if method == "getUpdates":
            assert data["allowed_updates"] == ["message", "edited_message", "message_reaction"]
            self.polls.append(data)
            self.offset = data["offset"]
            self.updates[:] = [u for u in self.updates if u["update_id"] >= self.offset]
            if not self.updates and data["timeout"]:
                await asyncio.sleep(0.01)  # wait-ok: simulate an idle long poll
            return success(self.updates[:100])
        if method == "setMySettings" and self.delay_mode:
            await asyncio.sleep(0.1)  # wait-ok: simulate a slow mode change while topic commands are ready
        return self.dispatch(method, data)

    def dispatch(self, method: str, data: dict) -> httpx.Response:
        if method == "getFile":
            return success({"file_path": data["file_id"]}) if data["file_id"] in self.files else failure(400)
        if method == "setMySettings":
            assert data["allows_users_to_create_topics"] is False
            self.enabled = data["has_topics_enabled"]
            return success(True)
        if method == "setMyCommands":
            assert data["scope"] == {"type": "chat", "chat_id": 9}
            if len(data["commands"]) > 100 or any(not re.fullmatch("[a-z0-9_]{1,32}", item["command"]) or not 1 <= len(item["description"]) <= 256 for item in data["commands"]):
                return failure(400)
            self.menu = data["commands"]
            return success(True)
        assert str(data["chat_id"]) == "9"
        if "message_thread_id" in data and (not self.enabled or data["message_thread_id"] not in self.topics):
            return failure(400)
        if method == "createForumTopic":
            if not self.enabled or not 1 <= len(data["name"]) <= 128:
                return failure(400)
            thread = 20 + len(self.topics)
            self.topics[thread] = data["name"]
            return success({"message_thread_id": thread})
        if method == "editForumTopic":
            if self.topics[data["message_thread_id"]] == data["name"]:
                return failure(400, "Bad Request: TOPIC_NOT_MODIFIED")
            self.topics[data["message_thread_id"]] = data["name"]
            return success(True)
        if method == "setMessageReaction":
            self.reactions.append(data)
            return success(True)
        assert method in {"sendMessage", "sendVoice", "sendPhoto", "sendDocument"}
        if method == "sendMessage":
            if not data["text"].strip() or len(data["text"].encode("utf-16-le")) > 8192:
                return failure(400)
            if data.get("parse_mode") == "MarkdownV2" and "!" in data["text"]:
                return failure(400, "Bad Request: can't parse entities")
        self.sent.append(data)
        return success({"message_id": len(self.sent)})


def success(result: object) -> httpx.Response:
    return httpx.Response(200, json={"ok": True, "result": result})


def failure(code: int, description: str = "Rejected") -> httpx.Response:
    return httpx.Response(code, json={"ok": False, "error_code": code, "description": description, "parameters": {"retry_after": 3}})


@pytest.fixture
def bot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Telegram:
    server = Telegram()
    folder = tmp_path / "skills/legion-telegram"
    shutil.copytree(source, folder / "channel")
    (folder / "SKILL.md").write_text("Telegram")
    shutil.copyfile(source.parent / "channel.json", folder / "channel.json")
    memory_program(monkeypatch, lambda source, write: module.TelegramProgram(source.readline, write, server, server.wait).run())
    return server


@dataclass
class Letter:
    message: OutsideMessage
    manifest: Manifest
    paths: dict[str, Path]
    number: int

    @property
    def text(self) -> str:
        return self.manifest.text


class TelegramSession:
    def __init__(self, folder: Path, bot: Telegram) -> None:
        self.folder = folder
        self.bot = bot
        self.source: asyncio.Queue[bytes] = asyncio.Queue()
        self.letters: asyncio.Queue[Letter] = asyncio.Queue()
        self.problems: asyncio.Queue[dict] = asyncio.Queue()
        self.pending: dict[int, asyncio.Future[dict]] = {}
        self.number = 0
        self.program = asyncio.create_task(module.TelegramProgram(self.source.get, self.write, bot, bot.wait).run())

    def feed(self, frame: dict) -> None:
        self.source.put_nowait(json.dumps(frame).encode() + b"\n")

    def write(self, line: bytes) -> None:
        frame = json.loads(line)
        if frame.get("call") == "letter":
            data = frame["data"]
            manifest = Manifest.model_validate(data.pop("manifest"))
            paths = {item["id"]: Path(item["path"]) for item in frame.get("paths", [])}
            self.letters.put_nowait(Letter(OutsideMessage.model_validate(data), manifest, paths, frame["id"]))
        elif frame.get("call") == "problem":
            self.problems.put_nowait(frame["data"])
            self.feed({"id": frame["id"], "result": None})
        else:
            self.pending.pop(frame["id"]).set_result(frame)

    async def call(self, name: str, data: object, paths: list[dict] | None = None) -> dict:
        self.number += 1
        future = self.pending[self.number] = asyncio.get_running_loop().create_future()
        self.feed({"id": self.number, "call": name, "data": data, "paths": paths or []})
        return await asyncio.wait_for(future, 4)

    async def open(self, secrets: dict, place: str, folder: Path) -> dict:
        return await self.call("open", {"secrets": secrets, "writer": "7", "place": place, "folder": str(folder)})

    async def read(self) -> Letter:
        return await asyncio.wait_for(self.letters.get(), 4)

    async def acknowledge(self, letter: Letter, receipt: OutsideReceipt) -> None:
        self.feed({"id": letter.number, "result": receipt.model_dump(mode="json", exclude_none=True)})

    async def send(self, delivery: Delivery) -> Result:
        paths = []
        for name, stream in delivery.files.items():
            path = self.folder / f"out-{name}"
            stream.seek(0)
            path.write_bytes(stream.read())
            paths.append({"id": name, "path": str(path)})
        reply = await self.call("entry", entry_view(delivery.entry, delivery.manifest), paths)
        return Result.model_validate(reply["result"])

    async def close(self) -> None:
        self.source.put_nowait(b"")
        await asyncio.wait_for(self.program, 4)


def load(tmp_path: Path, bot: Telegram) -> TelegramSession:
    return TelegramSession(tmp_path, bot)


async def until(condition: Callable[[], bool]) -> None:
    await asyncio.to_thread(eventually, condition, "fake Telegram update", timeout=4)


@pytest.mark.parametrize("check", ["restart", "attachments", "kind", "oversize-edit", "refused-edit", "restored-order"])
def test_through_service(tmp_path: Path, bot: Telegram, state: ServiceState, caplog: pytest.LogCaptureFixture, check: str) -> None:
    caplog.set_level(logging.DEBUG)
    safe = MemorySafe()
    stores = Stores(tmp_path)
    events = ProgramEvents()
    clock = Clock()
    clock.now = 1
    with (
        open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, entries_ready=events.signal) as mail,
        open_test_app(state, lambda: None, stores, mail, events, library=SkillLibrary(tmp_path), safe=safe, notices=PostNotices(stores.sessions, lambda *_: False, lambda _: True)) as app,
    ):
        with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
            [kind] = client.get("/post/owner/channels/kinds").json()
            assert kind["id"] == "telegram"
            assert kind["name"] == "Telegram"
            pairing = client.post(PAIR, json={"action": "start", "kind": "telegram", "name": " Fern_🪴 ", "values": {"bot_token": bot.key}}).raise_for_status().json()
            session = pairing["session"]
            assert "id" not in pairing
            page = eventually(lambda: value if (value := poll(client, session, "wait"))["code"] else {}, "code", timeout=4)
            assert "@test_bot" in page["shown"]
            code = page["code"]
            bot.add(1, text="written before")
            bot.add(2, text=code, chat={"id": -3, "type": "group"})
            bot.add(3, text=code, **{"from": {"id": 8, "is_bot": True}})
            bot.add(4, text=code)
            bot.add(5, text="later", chat={"id": -3, "type": "group"})
            confirm = poll(client, session, "confirm")
            assert confirm["person"] == "Alex @alex (7)"
            assert confirm["place"] == "9"
            assert bot.offset == 105
            assert bot.sent[0]["text"] == "The code is right. Continue in Legion."
            saved = client.post(PAIR, json={"action": "confirm", "session": session}).json()
            assert (saved["step"], saved["id"]) == ("connected", "fern")
            assert client.get(BASE).json()[0]["channel"]["name"] == " Fern_🪴 "
            assert client.patch(BASE + "/fern", json={"mode": "topics"}).is_success
            eventually(lambda: bot.enabled, "topics", timeout=5)
            talk(mail, "t")
            eventually(lambda: bot.topics, "created", timeout=5)
            if check == "kind":
                assert client.patch(BASE + "/fern", json={"mode": "simple"}, headers={"Prefer": "wait=2"}).is_success
                assert not bot.enabled
                bot.delay_mode = True
                assert client.patch(BASE + "/fern", json={"mode": "topics"}, headers={"Prefer": "wait=2"}).is_success
                assert bot.enabled
                assert mail.queue.pending("fern") == []
            bad_attachment = check in {"oversize-edit", "refused-edit"}
            if bad_attachment or check == "restored-order":
                eventually(lambda: not mail.queue.pending("fern"), "topic saved", timeout=5)
                topic = next(item for item in mail.topics.topic_statuses("fern") if item.id == "t")
                mail.orders.allow("fern", "t", topic.revision)
                clock.now = 124
            if bad_attachment:
                bot.files["original"] = b"photo"
                bot.add(6, caption="Merge it", photo=[{"file_id": "original", "file_unique_id": "original", "width": 10, "height": 10}], message_thread_id=20)
            else:
                bot.add(6, text="Merge it" if check == "restored-order" else "hello", message_thread_id=20)
            [letter] = eventually(mail.inbox.envelopes, "letter", timeout=5)
            assert dropped_messages(mail, "fern") == 1
            if check != "restart":
                launch = caller(tmp_path, mailbox(tmp_path, "repo", "stone"), guardian="stone")
                service = ServiceFolder(tmp_path)
                service.prepare()
                service.publish(state)
                with service.acquire():
                    post = PostClient(client, tmp_path, launch)
                    if check == "kind":
                        assert post.read(letter.letter_id).envelope.model_dump().get("source_kind") == "telegram"
                        assert post.take(letter.letter_id).envelope.model_dump().get("source_kind") == "telegram"
                        assert "legion-telegram" in post.summary(None)
                        bot.new_key = "42:" + "".join(choice(ascii_letters) for _ in range(32))
                        changed = client.patch(BASE + "/fern/options", json={"field": "bot_token", "value": bot.new_key})
                        assert changed.json() == ""
                        assert [sent["text"] for sent in bot.sent] == ["The code is right. Continue in Legion."]
                        if bot.new_key in client.get(BASE).text + caplog.text:
                            pytest.fail("The replacement token escaped")
                    elif bad_attachment:
                        post.take(letter.letter_id)
                        assert post.order(letter.letter_id, None).allowed
                        photo = {"file_id": "replacement", "file_unique_id": "replacement", "width": 10, "height": 10}
                        if check == "oversize-edit":
                            photo["file_size"] = 20 * 1024**2 + 1
                            expected = "This file is too big. Telegram gives a bot files up to 20 MB."
                        else:
                            expected = "This file is no longer available."
                        bot.add(7, message_id=6, edit_date=124, caption="Do not merge", photo=[photo], message_thread_id=20)
                        eventually(lambda: bot.offset == 108, "edit read", timeout=5)
                        assert any(attempt["text"] == expected and attempt["reply_parameters"]["message_id"] == 6 for attempt in bot.attempts)
                        assert not post.order(letter.letter_id, None).allowed
                        [edited] = [item for item in mail.inbox.envelopes() if item.edits == "6"]
                        edit = post.take(edited.letter_id)
                        assert edit.envelope.authority == "information"
                        assert edit.manifest == Manifest(text="Do not merge")
                        assert not post.order(edited.letter_id, None).allowed
                    elif check == "restored-order":
                        post.take(letter.letter_id)
                        assert post.order(letter.letter_id, None).allowed
                        bot.add(7, message_id=6, edit_date=124, text="/status", message_thread_id=20)
                        eventually(lambda: bot.offset == 108, "menu edit read", timeout=5)
                        assert not post.order(letter.letter_id, None).allowed
                        assert len(mail.inbox.envelopes()) == 1

                        clock.now = 125
                        bot.add(8, message_id=6, edit_date=125, text="Merge it", message_thread_id=20)
                        eventually(lambda: bot.offset == 109, "restored edit read", timeout=5)
                        [restored] = [item for item in mail.inbox.envelopes() if item.edits == "6"]
                        assert post.take(restored.letter_id).manifest.text == "Merge it"
                        assert post.order(restored.letter_id, None).allowed
                    else:
                        bot.files["report"] = b"edited file"
                        eventually(lambda: bot.offset == 107, "original read", timeout=5)
                        answers = len(bot.attempts)
                        bot.add(7, message_id=6, edit_date=124, text="hello", link_preview_options={"is_disabled": True}, message_thread_id=20)
                        eventually(lambda: bot.offset == 108, "unchanged edit read", timeout=5)
                        assert len(bot.attempts) == answers
                        bot.add(8, message_id=6, edit_date=125, text="one change", message_thread_id=20)
                        bot.add(9, update_id=108, message_id=6, edit_date=125, text="one change", message_thread_id=20)
                        bot.add(10, message_id=6, edit_date=125, caption="two changes", document={"file_id": "report", "file_unique_id": "report"}, message_thread_id=20)
                        eventually(lambda: bot.offset == 111, "all edits read", timeout=5)
                        original, first, second = mail.inbox.envelopes()
                        first_edit = post.read(first.letter_id)
                        assert first_edit.envelope.edits == original.message_id == "6"
                        assert first_edit.envelope.message_id == "6:125:108"
                        assert (first_edit.previous_text, first_edit.manifest.text) == ("hello", "one change")

                        edit = post.take(second.letter_id)
                        assert edit.envelope.edits == "6"
                        assert edit.envelope.message_id == "6:125:110"
                        assert (edit.previous_text, edit.manifest.text) == ("one change", "two changes")
                        assert [part.part_id for part in edit.manifest.parts] == ["report"]
                        eventually(lambda: bot.reactions, "sign on the edited message", timeout=5)
                        assert bot.reactions[-1]["message_id"] == 6
                        post.react(second.letter_id, "👍")
                        eventually(lambda: len(bot.reactions) == 2, "Guardian emoji", timeout=5)
                        assert bot.reactions[-1]["message_id"] == 6
                        paths = [tmp_path / name for name in ("shot.png", "spoken.OGG", "music.mp3")]
                        for path in paths:
                            path.write_bytes(b"fixture")
                        assert post.send_topics("An answer", paths, "reply", reply_to=second.letter_id).status == "accepted"
                        eventually(lambda: len(bot.uploads) == 3, "reply files", timeout=5)
                        assert bot.calls[-3:] == ["sendPhoto", "sendVoice", "sendDocument"]
                        assert [piece["reply_parameters"]["message_id"] for piece in bot.sent[-4:]] == [6] * 4

                        count = len(mail.inbox.envelopes())
                        for update, message, emoji in [(111, len(bot.sent) - 3, "👍"), (112, len(bot.sent) - 3, "🌊"), (113, 600, "👍")]:
                            bot.updates.append(
                                {
                                    "update_id": update,
                                    "message_reaction": {
                                        "chat": {"id": 9},
                                        "user": {"id": 7},
                                        "message_id": message,
                                        "new_reaction": [{"type": "emoji", "emoji": emoji}],
                                    },
                                }
                            )
                        eventually(lambda: bot.offset == 114, "the owner's emojis read", timeout=5)
                        assert len(mail.inbox.envelopes()) == count
                        [emoji] = post.read(second.letter_id).owner_emojis
                        assert (emoji.emoji, emoji.message) == ("🌊", "An answer")
                        assert post.read(second.letter_id).owner_emojis == []
                return
            mail.queue.send_test("fern", "t", "topics")
            eventually(lambda: len(bot.sent) == 2, "sent", timeout=5)
            assert bot.sent[-1]["message_thread_id"] == 20
            bot.pause_download = True
            bot.files["report"] = b"resume"
            bot.add(7, document={"file_id": "report", "file_unique_id": "unique", "file_name": "report"}, message_thread_id=20)
            eventually(bot.downloading.is_set, "started the file", timeout=5)
            hidden(bot, caplog.text + str(page) + str(confirm) + client.get(BASE).text)
        assert bot.closed == 2
        bot.pause_download = False
        bot.menu.clear()  # The bot still has the menu from before this Legion version.
        with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as resumed:
            eventually(lambda: bot.menu == [{"command": "dashboard", "description": "Open the dashboard"}], "the refreshed bot menu", timeout=5)
            eventually(lambda: bot.offset == 108, "confirmed both updates", timeout=5)
            assert len(mail.inbox.envelopes()) == 2
            assert bot.calls.count("report") == 2
            assert not resumed.get(BASE).json()[0]["failed"]
        assert bot.closed == 3
        hidden(bot, caplog.text)


def hidden(bot: Telegram, text: str) -> None:
    if bot.key in text:
        pytest.fail("Bot key escaped")


def message(text: str) -> Delivery:
    return Delivery(Entry(id="e", kind="message", topic=None), Manifest(text=text))


async def test_restart(tmp_path: Path, bot: Telegram) -> None:
    bot.add(1, text="one")
    bot.add(2, text="two")
    part = load(tmp_path, bot)
    assert "result" in await part.open({"bot_token": bot.key}, "9", tmp_path)
    first = await part.read()
    assert isinstance(first, Letter)
    assert bot.polls[0]["timeout"] == 0
    assert bot.offset == 0
    assert first.text == "one"
    await part.acknowledge(first, OutsideReceipt(status="accepted"))
    second = await part.read()
    assert isinstance(second, Letter)
    assert second.text == "two"
    await part.close()
    part = load(tmp_path, bot)
    bot.polls.clear()
    await part.open({"bot_token": bot.key}, "9", tmp_path)
    second_again = await part.read()
    assert second_again.message == second.message
    assert second_again.text == second.text
    assert bot.polls[0]["timeout"] == 0
    assert bot.offset == 102
    await part.acknowledge(second_again, OutsideReceipt(status="accepted"))
    await until(lambda: bot.offset == 103)
    await part.close()


async def test_partial_delivery(opened: TelegramSession, bot: Telegram) -> None:
    bot.faults.extend([0, 429, httpx.ReadError])
    assert await opened.send(message("a" * 4097)) == Result(status="unconfirmed", message_ids=["1"])
    assert bot.waits == [3]


@pytest.fixture
async def opened(tmp_path: Path, bot: Telegram) -> AsyncIterator[TelegramSession]:
    part = load(tmp_path, bot)
    await part.open({"bot_token": bot.key}, "9", tmp_path)
    try:
        yield part
    finally:
        await part.close()


def command(change: Command, provider: str | None = None) -> Delivery:
    return Delivery(Entry(id="e", kind="command", topic=change.topic, provider_topic=provider, command=change))


async def accept(part: TelegramSession) -> Letter:
    incoming = await part.read()
    assert isinstance(incoming, Letter)
    await part.acknowledge(incoming, OutsideReceipt(status="accepted"))
    return incoming


async def test_topics_and_menu(tmp_path: Path, bot: Telegram) -> None:
    part = load(tmp_path, bot)
    await part.open({"bot_token": bot.key}, "9", tmp_path)
    add = command(Command(kind="topic_add", topic="work", name="Work"))
    assert await part.send(add) == Result(status="retry")
    assert not bot.calls
    assert await part.send(command(Command(kind="mode_update", mode="topics"))) == Result(status="done")
    menu = Command.model_validate({"kind": "menu_update", "items": [{"name": "first_1", "text": "Try this"}]})
    results = await asyncio.gather(part.send(add), part.send(command(menu)))
    assert results == [Result(status="done", topic_id="20"), Result(status="done")]
    assert bot.menu == [{"command": "first_1", "description": "Try this"}]
    await part.close()
    part = load(tmp_path, bot)
    await part.open({"bot_token": bot.key}, "9", tmp_path)
    assert await part.send(add) == results[0]
    assert bot.calls.count("createForumTopic") == 1
    assert await part.send(command(Command(kind="topic_update", topic="work", name="Later"), "20")) == Result(status="done")
    assert bot.topics == {20: "Later"}
    bot.add(1, text="/first_1", message_thread_id=20, reply_to_message={"message_id": 99, "forum_topic_created": {}})
    bot.add(2, text="/missing", reply_to_message={"message_id": 12})
    bot.add(3, text="unknown", message_thread_id=90)
    bot.add(4, text="gone", message_thread_id=20)
    choice = await accept(part)
    assert choice.text == "/first_1"
    assert choice.message.answers is None
    assert choice.message.topic == "work"
    unknown = await accept(part)
    assert unknown.message.topic is None
    assert unknown.text == "/missing"
    assert unknown.message.answers == "12"
    assert await part.send(command(Command(kind="topic_delete", topic="work"), "20")) == Result(status="done")
    assert bot.topics == {20: "Later"}
    await part.close()
    part = load(tmp_path, bot)
    await part.open({"bot_token": bot.key}, "9", tmp_path)
    removed = await part.read()
    assert isinstance(removed, Letter)
    assert removed.message.topic == "work"
    await part.acknowledge(removed, OutsideReceipt(status="unread", answer="Nobody reads this topic."))
    await until(lambda: len(bot.attempts) == 2)
    assert [item["reply_parameters"]["message_id"] for item in bot.attempts] == [3, 4]
    assert bot.sent == [{"chat_id": 9, "message_thread_id": 20, "text": "Nobody reads this topic.", "reply_parameters": {"message_id": 4}}]
    await part.close()
    hidden(bot, await asyncio.to_thread((tmp_path / "state.json").read_text))


async def test_topics_come_back(opened: TelegramSession, bot: Telegram) -> None:
    async def switch(mode: Literal["simple", "topics"]) -> None:
        assert await opened.send(command(Command(kind="mode_update", mode=mode))) == Result(status="done")

    async def add(name: str) -> Result:
        return await opened.send(command(Command(kind="topic_add", topic="work", name=name)))

    await switch("topics")
    first = await add("Work")
    # The first answer was lost, and the owner renamed the topic meanwhile.
    assert await add("Later") == first
    assert bot.topics == {20: "Later"}
    bot.faults.append(503)
    assert await add("Later") == Result(status="retry")
    await switch("simple")
    await switch("topics")
    assert await add("Later") == first
    del bot.topics[20]
    bot.topics[30] = "Other"
    assert (await add("L" * 200)).topic_id == "21"
    assert bot.topics[21] == "L" * 128


async def test_mode_and_place(tmp_path: Path, bot: Telegram) -> None:
    part = load(tmp_path, bot)
    await part.open({"bot_token": bot.key}, "9", tmp_path)
    add = command(Command(kind="topic_add", topic="work", name="Work"))
    await part.send(command(Command(kind="mode_update", mode="topics")))
    await part.send(add)
    await part.close()
    part = load(tmp_path, bot)
    await part.open({"bot_token": bot.key}, "10", tmp_path)
    assert await part.send(add) == Result(status="retry")
    await part.send(command(Command(kind="mode_update", mode="simple")))
    assert not bot.enabled
    bot.add(1, text="old", message_thread_id=20, chat={"id": 10, "type": "private"})
    await until(lambda: bool(bot.attempts))
    assert bot.attempts[-1]["text"] == "Nobody reads this topic."
    await part.close()


@pytest.mark.usefixtures("opened")
async def test_refusals_and_notes(bot: Telegram) -> None:
    bot.add(1, forum_topic_created={})
    bot.add(2, pinned_message={})
    bot.add(3, sticker={"is_animated": True, "is_video": False})
    bot.add(4, document={"file_size": 20 * 1024**2 + 1})
    bot.add(5, location={})
    bot.add(6, poll={})
    bot.add(7, document={"file_name": "odd"})
    bot.add(8, contact={})
    bot.add(5, update_id=109, edit_date=124, location={"latitude": 1, "longitude": 2})
    bot.faults.extend([429] * 6)
    await until(lambda: bot.offset == 110)
    assert [call["reply_parameters"]["message_id"] for call in bot.attempts] == list(range(3, 9))
    assert bot.attempts[0]["text"] == "Legion cannot carry this kind of message."
    assert bot.attempts[1]["text"] == "This file is too big. Telegram gives a bot files up to 20 MB."
    assert not bot.waits


async def test_forwarded(opened: TelegramSession, bot: Telegram) -> None:
    bot.add(1, text="x", forward_origin={"sender_user": {"first_name": "Ada"}})
    bot.add(2, text="y", forward_origin={"type": "hidden_user"})
    bot.add(3, text="z", via_bot={"first_name": "Other"})
    for name in ("Ada", "", "Other"):
        incoming = await accept(opened)
        assert incoming.message.sender == name
        assert not incoming.message.own_word


async def test_album_and_files(opened: TelegramSession, bot: Telegram) -> None:
    large = {"file_id": "large", "file_unique_id": "stable", "width": 10, "height": 10}
    small = {**large, "file_id": "small", "width": 1}
    bot.files["large"] = b"0123456789"
    bot.add(1, photo=[large, small], media_group_id="a", caption="first")
    bot.add(2, photo=[small], media_group_id="a")
    first = await opened.read()
    assert isinstance(first, Letter)
    assert first.message.id == "1"
    assert first.message.written_at == 123
    assert first.text == "first"
    [item] = first.manifest.parts
    assert item.part_id == "stable"
    assert first.paths["stable"].read_bytes() == b"0123456789"
    assert item.digest == hashlib.sha256(b"0123456789").hexdigest()
    await opened.acknowledge(first, OutsideReceipt(status="accepted"))
    await until(lambda: bool(bot.attempts))
    assert bot.attempts[-1]["text"] == "This file is no longer available."
    for number, kind in enumerate(["voice", "video", "audio", "document", "video_note", "animation"], 3):
        bot.add(number, **{kind: {"file_id": "large", "file_unique_id": kind, "file_size": 20 * 1024**2, "file_name": "test", "mime_type": "audio/ogg"}})
        incoming = await opened.read()
        [item] = incoming.manifest.parts
        assert item.voice == (kind == "voice")
        assert item.display_name == "test"
        assert item.type == "audio/ogg"
        await opened.acknowledge(incoming, OutsideReceipt(status="accepted"))

    for number, sticker in enumerate([{"emoji": "😉"}, {"emoji": "😉", "is_animated": True}, {"emoji": "😉", "is_video": True}, {}], 9):
        bot.add(number, sticker={"file_id": "large", "file_unique_id": "sticker", **sticker})
        incoming = await opened.read()
        assert incoming.text == ("Sticker: 😉" if sticker else "Sticker")
        assert incoming.message.informational
        assert len(incoming.manifest.parts) == (0 if sticker.get("is_animated") or sticker.get("is_video") else 1)
        if incoming.manifest.parts:
            assert incoming.manifest.parts[0].type == "image/webp"
        await opened.acknowledge(incoming, OutsideReceipt(status="accepted"))


@pytest.mark.parametrize("prefix", ["one\n\n", "one\n", "one ", "a" * 4095, "🐈" * 2048], ids=["paragraph", "line", "space", "hard", "utf16"])
async def test_splitting(opened: TelegramSession, bot: Telegram, prefix: str) -> None:
    text = prefix + "🐈" * 2000 + "!" * 96
    assert await opened.send(message(text)) == Result(status="arrived", message_ids=["1", "2"])
    assert bot.calls == ["sendMessage"] * 3
    assert bot.sent[0]["parse_mode"] == "MarkdownV2"
    assert bot.sent[0]["text"] == prefix
    assert bot.sent[1]["text"] == text[len(prefix) :]
    assert "parse_mode" not in bot.sent[1]


def file(mime: str, *, size: int = 3, voice: bool = False) -> Part:
    return Part(part_id="f", display_name="test", type=mime, voice=voice, digest="0" * 64, size=size)


@pytest.mark.parametrize(
    ("mime", "voice", "method"),
    [
        ("image/jpeg", False, "sendPhoto"),
        ("image/png", False, "sendPhoto"),
        ("image/webp", False, "sendPhoto"),
        ("audio/ogg", True, "sendVoice"),
        ("audio/mpeg", True, "sendDocument"),
        ("audio/mp4", True, "sendDocument"),
        ("audio/wav", True, "sendDocument"),
        ("audio/ogg", False, "sendVoice"),
    ],
)
async def test_upload(opened: TelegramSession, bot: Telegram, mime: str, voice: bool, method: str) -> None:
    delivery = Delivery(message("").entry, Manifest(text="hello", parts=[file(mime, voice=voice)]), {"f": io.BytesIO(b"abc")})
    assert await opened.send(delivery) == Result(status="arrived", message_ids=["1", "2"])
    assert bot.calls == ["sendMessage", method]
    assert b"abc" in bot.uploads[0]


async def test_upload_limits_and_repeat(opened: TelegramSession, bot: Telegram) -> None:
    oversized = file("image/jpeg", size=50 * 1024**2 + 1)
    assert await opened.send(Delivery(message("").entry, Manifest(text="stop", parts=[oversized]))) == Result(status="failed", reason="too_large")
    assert not bot.calls
    payload = b"x" * (Delivery.block_bytes + 1)
    bot.faults.extend([400, 429])
    delivery = Delivery(message("").entry, Manifest(text="", parts=[file("image/png", size=len(payload))]), {"f": io.BytesIO(payload)})
    assert await opened.send(delivery) == Result(status="arrived", message_ids=["1"])
    assert bot.calls == ["sendPhoto", "sendDocument", "sendDocument"]
    assert payload in bot.uploads[-1]
    assert bot.waits == [3]


async def test_blank_pieces(opened: TelegramSession) -> None:
    assert await opened.send(message("a" * 4096 + "\n")) == Result(status="arrived", message_ids=["1"])


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("**Legion is running**\n\n- River is ready.", "*Legion is running*\n\n" + r"\- River is ready\."),
        ("**Limits**\n```python\ndef f(**a, **b):\n    pass\n```", "*Limits*\n```python\ndef f(**a, **b):\n    pass\n```"),
        ("**Done.** See `shop_api`", r"*Done\.* See " + "`shop_api`"),
        (r"**a_b** 1\.5 done\.", r"*a\_b* 1\.5 done\."),
        ("**See** [docs](https://example.test/a_b)", "*See* [docs](https://example.test/a_b)"),
        (r"**Done** in C:\Users\name", r"*Done* in C:\\Users\\name"),
        ("**Read [v1.2](https://example.test/a)**", r"*Read [v1\.2](https://example.test/a)*"),
        ("**Use `shop_api` and [docs](https://example.test/a_b)**", "*Use `shop_api` and [docs](https://example.test/a_b)*"),
        ("```\ndef f(**a, **b):\n    pass\n```", "```\ndef f(**a, **b):\n    pass\n```"),
        (
            "> **Warning**\n>  See `shop_api` and [docs](https://example.test/a_b)\\.\nReady.",
            ">*Warning*\n> See `shop_api` and [docs](https://example.test/a_b)\\.\nReady\\.",
        ),
        (
            "> **⏸️ STOPPED - WAITING FOR YOU**\n> Choose a test bed.",
            ">*⏸️ STOPPED \\- WAITING FOR YOU*\n>Choose a test bed\\.",
        ),
        ("**Limits**\n2 > 1", "*Limits*\n2 \\> 1"),
        ("**Example**\n```\n> prompt\n```", "*Example*\n```\n> prompt\n```"),
        ("**Example**\n\\> literal", "*Example*\n\\> literal"),
        ("**> literal**", r"*\> literal*"),
        ("> Native quote", "> Native quote"),
    ],
)
async def test_markdown_in_chat(opened: TelegramSession, bot: Telegram, text: str, expected: str) -> None:
    await opened.send(message(text))
    assert bot.sent[-1]["text"] == expected
    assert bot.sent[-1]["parse_mode"] == "MarkdownV2"


async def test_a_long_answer_keeps_its_bold_headings(opened: TelegramSession, bot: Telegram) -> None:
    await opened.send(message(("**Account**\n" + "- row.\n" * 8 + "\n") * 65))
    assert all(entry["parse_mode"] == "MarkdownV2" and "**" not in entry["text"] for entry in bot.sent)
    assert sum(entry["text"].count("*Account*") for entry in bot.sent) == 65


async def test_reaction(opened: TelegramSession, bot: Telegram) -> None:
    entry = Delivery(Entry(id="e", kind="reaction", topic=None, message="33", emoji="🌊"))
    assert await opened.send(entry) == Result(status="done")
    assert bot.reactions == [{"chat_id": 9, "message_id": 33, "reaction": [{"type": "emoji", "emoji": "🌊"}]}]
    bot.faults.append(400)
    assert await opened.send(entry) == Result(status="failed", reason="unsupported")


async def test_errors(opened: TelegramSession, bot: Telegram, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for fault in (401, 404, 409):
        bot.faults.append(fault)
        assert await opened.send(message("x")) == Result(status="retry")
    for fault, status in {
        httpx.ConnectError: "retry",
        httpx.ConnectTimeout: "retry",
        httpx.ProxyError: "retry",
        httpx.WriteError: "unconfirmed",
        httpx.ReadTimeout: "unconfirmed",
        500: "unconfirmed",
        400: "failed",
        403: "failed",
    }.items():
        bot.faults.append(fault)
        result = await opened.send(message("x"))
        assert result.status == status
        hidden(bot, str(result))
    for fault in (400, httpx.ConnectError, 503):
        bot.faults.extend([0, fault])
        result = await opened.send(message("x" * 4097))
        assert result.message_ids == [str(len(bot.sent))]
        assert result.status == ("unconfirmed" if fault == 503 else "failed")
    bot.faults.extend([0, 401])
    assert await opened.send(message("x" * 4097)) == Result(status="failed", reason="unavailable", message_ids=[str(len(bot.sent))])
    for fault in (httpx.ReadTimeout, 503):
        bot.faults.append(fault)
        assert await opened.send(command(Command(kind="mode_update", mode="topics"))) == Result(status="retry")
    await opened.send(command(Command(kind="mode_update", mode="topics")))
    bot.faults.append(503)
    assert (await opened.send(command(Command(kind="topic_add", topic="work", name="Work")))).status == "failed"
    hidden(bot, caplog.text)


async def test_token(tmp_path: Path, bot: Telegram) -> None:
    for key in ("", "a", bot.key + "/", bot.key + " ", bot.key + "?", bot.key + "\n", bot.key + ":"):
        part = load(tmp_path, bot)
        reply = await part.open({"bot_token": key}, "9", tmp_path)
        assert reply["error"]["code"] == "key"
        await part.close()
    assert not bot.calls
    for fault, code in {401: "key", 404: "key", 409: "channel", httpx.ConnectTimeout: "connection"}.items():
        bot.read_faults.append(fault)
        part = load(tmp_path, bot)
        try:
            reply = await part.open({"bot_token": bot.key}, "9", tmp_path)
        finally:
            await part.close()
        problem = reply["error"]
        assert problem["code"] == code
        if fault == 409:
            assert problem["detail"] == "Another program already reads this bot. Stop it there first."
        hidden(bot, str(problem))
    part = load(tmp_path, bot)
    reply = await part.open({"bot_token": bot.key + "a"}, "9", tmp_path)
    assert reply["error"]["code"] == "key"
    await part.close()


async def test_files_in_topic_and_photo_limit(opened: TelegramSession, bot: Telegram) -> None:
    await opened.send(command(Command(kind="mode_update", mode="topics")))
    await opened.send(command(Command(kind="topic_add", topic="work", name="Work")))
    payload = b"x" * (10 * 1024**2 + 1)
    first = file("image/png", size=len(payload))
    second = file("audio/ogg", voice=True).model_copy(update={"part_id": "v"})
    entry = Entry(id="m", kind="message", topic="work")
    delivery = Delivery(entry, Manifest(text="hello", parts=[first, second]), {"f": io.BytesIO(payload), "v": io.BytesIO(b"ogg")})
    assert await opened.send(delivery) == Result(status="arrived", message_ids=["1", "2", "3"])
    assert bot.calls[-3:] == ["sendMessage", "sendDocument", "sendVoice"]
    assert [data["message_thread_id"] for data in bot.sent] == [20] * 3


async def test_download_failure_is_private(opened: TelegramSession, bot: Telegram, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    bot.files["photo"] = b"ok"
    bot.add(1, document={"file_id": "photo", "file_unique_id": "stable"})
    bot.faults.extend([0, httpx.ReadError])
    problem = await asyncio.wait_for(opened.problems.get(), 4)
    assert problem == {"code": "connection", "detail": ""}
    await opened.close()
    again = load(opened.folder, bot)
    await again.open({"bot_token": bot.key}, "9", opened.folder)
    incoming = await again.read()
    assert incoming.message.id == "1"
    assert incoming.paths["stable"].read_bytes() == b"ok"
    await again.acknowledge(incoming, OutsideReceipt(status="accepted"))
    await again.close()
    hidden(bot, caplog.text)
