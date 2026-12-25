import asyncio
from contextlib import nullcontext
import hashlib
import json
import re
from collections.abc import AsyncGenerator, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_hex
from time import time

import pytest
import test_channel_pages as pages
import test_post_door
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.host._channel_client import ChannelClient
from legion.host._door import make_app
from legion.host._post_door import PostDoor
from legion.host._service_state import ServiceState
from legion.services.post import (
    MailStore,
    Manifest,
    Message,
    OutsideMessage,
    OutsideReceipt,
    Part,
    Reader,
    Result,
    Topic,
)
from legion.services.post._safe import SafeLockedError, SafeMissingError
from legion.services.post._skill_library import SkillLibrary
from legion.services.post.skill import (
    Delivery,
    Identity,
    Incoming,
    Steps,
    KeyRefusedError,
)
from legion.services.stores import Stores
from waiting import eventually

state = test_post_door.state
client = test_post_door.client
channels = pages.channels
service = pages.service

BASE = "/post/owner/channels"
PAIR = BASE + "/pairing"


class MemorySafe:
    def __init__(self) -> None:
        self.saved: dict[str, str] = {}
        self.locked = False
        self.missing = False

    def read(self, reference: str) -> str | None:
        if self.locked:
            raise SafeLockedError
        return self.saved.get(reference)

    def save(self, reference: str, key: str) -> None:
        if self.locked:
            raise SafeLockedError
        self.saved[reference] = key

    def delete(self, reference: str) -> None:
        if self.missing:
            raise SafeMissingError
        if self.locked:
            raise SafeLockedError
        del self.saved[reference]


@dataclass
class Lantern:
    safe: MemorySafe = field(default_factory=MemorySafe)
    key: str = field(default_factory=lambda: token_hex(16), repr=False)
    account: str = "light"
    now: float = 1
    results: list[Result] = field(default_factory=list)
    code: asyncio.Future[str] = field(init=False, repr=False)
    incoming: list[Incoming] = field(default_factory=list)
    seen: list[str] = field(default_factory=list)
    answers: list[str | None] = field(default_factory=list)
    chunks: list[bytes] = field(default_factory=list)
    cancelled: set[str] = field(default_factory=set)
    sent: list[Delivery] = field(default_factory=list)
    opened: int = 0
    fault: str = ""
    folder: Path | None = None

    def reply(self, code: str) -> None:
        self.code.get_loop().call_soon_threadsafe(self.code.set_result, code)


def check_hidden(lantern: Lantern, text: str) -> None:
    if lantern.key in text:
        pytest.fail("The provider key escaped")


class Lamp:
    def __init__(self, server: Lantern) -> None:
        self.server = server

    async def pair(self, steps: Steps) -> Identity:
        key = await steps.ask("Lantern key", "Paste the key", secret=True)
        if self.server.fault == "pair":
            raise ValueError("address/" + key)
        steps.show("Lamp\x1b[1m " + key)
        expected = steps.code("Send this code")
        steps.wait("Waiting for the code")
        while True:
            self.server.code = asyncio.get_running_loop().create_future()
            received = await self.server.code
            if self.server.fault == "bad-proof" or received.replace(" ", "") == expected:
                return Identity(self.server.account, "@lamp", "one", "Alex", "home", received)

    async def open(self, key: str, place: str, folder: Path) -> None:
        self.server.opened += 1
        if self.server.fault == "hang-open":
            await asyncio.Future()
        if self.server.fault == "refused":
            raise KeyRefusedError(key)
        if self.server.fault == "open" and self.server.opened <= 2:
            raise ValueError("address/" + key)
        self.server.folder = folder
        (folder / "cursor").write_text("0")

    async def close(self) -> None:
        pass

    async def read(self) -> Incoming | None:
        if self.server.fault == "slow":
            try:
                await asyncio.Future()
            finally:
                self.server.cancelled.add("read")
        return self.server.incoming[0] if self.server.incoming else None

    async def acknowledge(self, message: OutsideMessage, receipt: OutsideReceipt) -> None:
        self.server.answers.append(receipt.answer)
        self.server.seen.append(receipt.status)
        self.server.incoming.pop(0)

    async def send(self, delivery: Delivery) -> Result:
        self.server.sent.append(delivery)
        for stream in delivery.files.values():
            while chunk := await asyncio.to_thread(stream.read, delivery.block_bytes):
                self.server.chunks.append(chunk)
        if delivery.entry.kind == "message" and self.server.fault in {"hang", "slow"}:
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                self.server.cancelled.add("send")
                return Result(status="arrived")
        if delivery.entry.kind == "message":
            if self.server.results:
                return self.server.results.pop(0)
            return Result(status="arrived")
        if delivery.entry.command and delivery.entry.command.kind == "topic_add":
            return Result(status="done", topic_id="room")
        return Result(status="done")


@pytest.fixture
def lantern(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Lantern:
    server = Lantern()
    folder = tmp_path / "skills" / "legion-lantern"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("Lantern")
    (folder / "channel.json").write_text(
        json.dumps(
            {
                "id": "lantern",
                "name": "Lantern",
                "description": "A light",
                "part": "lamp.py",
                "capabilities": {"toLegion": ["text", "files", "menu"], "fromLegion": ["text", "files", "emojis"], "modes": ["topics", "simple"]},
            }
        )
    )
    (folder / "lamp.py").write_text("from test_skill_channels import Lamp, server\ndef Part(): return Lamp(server)\n")
    monkeypatch.setitem(globals(), "server", server)
    return server


@pytest.fixture
def app(tmp_path: Path, state: ServiceState, lantern: Lantern) -> Iterator[FastAPI]:
    with MailStore(tmp_path, session_exists=lambda _: True, clock=lambda: lantern.now, messages_per_minute=1) as mail, PostDoor.open(Stores(tmp_path), lambda: mail) as door:
        app = make_app(state, lambda: None, door, library=SkillLibrary(tmp_path), safe=lantern.safe, clock=lambda: lantern.now)
        app.state.mail = mail
        yield app


def poll(client: TestClient, session: str, step: str) -> dict:
    def read() -> dict:
        page = client.post(PAIR, json={"action": "poll", "session": session}).json()
        return page if page.get("step") == step else {}

    return eventually(read, step, timeout=4)


def begin(client: TestClient, lantern: Lantern, *, replace: bool = False, channel: str = "fern") -> dict:
    session = client.post(PAIR, json={"action": "start", "kind": "lantern", "id": channel, "replace": replace}).json()["session"]
    assert poll(client, session, "ask")["secret"]
    client.post(PAIR, json={"action": "answer", "session": session, "answer": lantern.key})
    if lantern.fault == "pair":
        return poll(client, session, "error")
    page = poll(client, session, "wait")
    if not page["code"]:
        page = eventually(lambda: value if (value := poll(client, session, "wait"))["code"] else {}, "code", timeout=4)
    check_hidden(lantern, str(page))
    return page


def confirm(client: TestClient, lantern: Lantern, *, replace: bool = False, channel: str = "fern") -> str:
    page = begin(client, lantern, replace=replace, channel=channel)
    lantern.reply(page["code"])
    session = page["session"]
    assert poll(client, session, "confirm")["person"] == "Alex (one)"
    return session


def connect(client: TestClient, lantern: Lantern) -> None:
    session = confirm(client, lantern)
    assert client.get(BASE).json() == []
    assert not lantern.safe.saved
    assert client.post(PAIR, json={"action": "confirm", "session": session}).json()["step"] == "connected"


def test_missing_safe_and_old_skill(tmp_path: Path, state: ServiceState, lantern: Lantern) -> None:
    old = tmp_path / "skills" / "legion-existing"
    old.mkdir()
    (old / "channel.json").write_text('{"schemaVersion":1,"id":"existing"}')
    (old / "SKILL.md").write_text("Existing")
    assert list(SkillLibrary(tmp_path).kinds()) == ["lantern"]
    assert not lantern.safe.saved
    with MailStore(tmp_path, session_exists=lambda _: True) as mail, PostDoor.open(Stores(tmp_path), lambda: mail) as door:
        app = make_app(state, lambda: None, door, library=SkillLibrary(tmp_path))
        with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
            assert client.get(BASE + "/kinds", headers={"legion-call-id": "guardian"}).status_code == 403
            assert client.post(PAIR, headers={"legion-call-id": "guardian"}, json={"action": "start"}).status_code == 403
            session = client.post(PAIR, json={"action": "start", "kind": "lantern", "id": "fern"}).json()["session"]
            assert "no safe" in poll(client, session, "error")["text"]


@pytest.mark.parametrize("case", ["wrong", "expired", "other", "reused", "left"])
def test_pairing_requires_its_own_live_code_and_yes(client: TestClient, lantern: Lantern, case: str) -> None:
    page = begin(client, lantern)
    session = page["session"]
    assert client.post(PAIR, json={"action": "confirm", "session": session}).is_error
    if case == "expired":
        lantern.now += 600
    elif case == "left":
        client.post(PAIR, json={"action": "cancel", "session": session})
    else:
        if case == "reused":
            lantern.reply(page["code"])
            poll(client, session, "confirm")
            client.post(PAIR, json={"action": "cancel", "session": session})
            session = begin(client, lantern)["session"]
        if case == "other":
            session = begin(client, lantern, channel="elm")["session"]
            client.post(PAIR, json={"action": "cancel", "session": page["session"]})
        lantern.fault = "bad-proof"
        lantern.reply("invalid" if case == "wrong" else page["code"])
        poll(client, session, "error")
    assert client.post(PAIR, json={"action": "confirm", "session": session}).is_error
    assert not lantern.safe.saved
    assert not client.get(BASE).json()


def test_pairing_skips_strangers_and_ignores_spaces(client: TestClient, lantern: Lantern) -> None:
    page = begin(client, lantern)
    assert re.fullmatch(r"[0-9]{3} [0-9]{3}", page["code"])
    first = lantern.code
    lantern.reply("hello")
    eventually(lambda: lantern.code is not first, "still listening", timeout=4)
    lantern.reply(" ".join(page["code"]))
    assert poll(client, page["session"], "confirm")["person"] == "Alex (one)"
    assert not client.get(BASE).json()


def test_pages(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, channels: ChannelClient, lantern: Lantern, client: TestClient) -> None:
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _: nullcontext(client))

    def act(screen: pages.Screen) -> None:
        screen.step(pages.ENTER, "Lantern")
        screen.step(pages.ENTER + pages.ENTER + "fern" + pages.ENTER + pages.DOWN + pages.ENTER, "Paste the key")
        screen.step(lantern.key + pages.ENTER, "Send this code")
        lantern.reply(re.findall(r"[0-9]{3} [0-9]{3}", screen.output.getvalue())[-1])
        screen.see("Is this you?")
        screen.step(pages.DOWN + pages.ENTER, "Send this code")
        assert not channels.channels()
        assert not lantern.safe.saved
        lantern.reply(re.findall(r"[0-9]{3} [0-9]{3}", screen.output.getvalue())[-1])
        screen.see("Is this you?")
        screen.step(pages.ENTER, "What is it for?")
        screen.step(pages.ESC, "Connected fern")
        screen.press(pages.ESC)

    screen = pages.drive(monkeypatch, tmp_path, act)
    check_hidden(lantern, screen)
    assert pages.found(channels).kind == "lantern"


def test_safe_restart_and_refusal(lantern: Lantern, app: FastAPI, state: ServiceState) -> None:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
        connect(client, lantern)
        eventually(lambda: lantern.opened, "opened", timeout=4)
        mail: MailStore = app.state.mail
        mail.catalog.save_topic("fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
        lantern.fault = "hang"
        mail.outgoing.send_test("fern", None, "simple")
        eventually(lambda: any(d.manifest for d in lantern.sent), "handed", timeout=5)
    lantern.safe.locked = True
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as resumed:
        eventually(lambda: "Waiting for the safe" in resumed.get(BASE).text, "locked", timeout=4)
        assert resumed.get(BASE).json()[0]["unconfirmed"]
        lantern.fault = "refused"
        lantern.safe.locked = False
        eventually(lambda: "key was refused" in resumed.get(BASE).text, "refused", timeout=4)


def test_error_and_key_change(client: TestClient, lantern: Lantern, caplog: pytest.LogCaptureFixture) -> None:
    lantern.fault = "pair"
    page = begin(client, lantern)
    check_hidden(lantern, str(page))
    lantern.fault = "open"
    connect(client, lantern)
    eventually(lambda: lantern.opened == 3, "retry", timeout=6)
    check_hidden(lantern, caplog.text + client.get(BASE).text)
    assert sum("fern" in line and "ValueError" in line for line in caplog.messages) == 1
    assert "address/" not in caplog.text
    lantern.account = "other"
    lantern.key = token_hex(16)
    session = confirm(client, lantern, replace=True)
    assert "same account" in client.post(PAIR, json={"action": "confirm", "session": session}).text
    check_hidden(lantern, str(lantern.safe.saved))
    lantern.account = "light"
    session = confirm(client, lantern, replace=True)
    assert client.post(PAIR, json={"action": "confirm", "session": session}).is_success
    if lantern.key not in lantern.safe.saved.values():
        pytest.fail("New key was not saved")


def test_letters_and_commands(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    # The file contains this same run of bytes and must arrive unchanged.
    lantern.key = "x" * 32
    connect(client, lantern)
    mail: MailStore = app.state.mail
    path = BASE + "/fern"
    assert client.patch(path, json={"capability": {"group": "incoming", "value": "text", "on": False}}).status_code == 403
    assert client.patch(path, json={"mode": "topics"}).is_success
    mail.catalog.save_topic("fern", Topic(id="t", name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    assert client.patch(path, json={"menu": {"id": "a", "add": True, "command": "hello", "description": "Hi", "text": "Hi"}}).is_success
    downloads = []
    payload = b"x" * (128 * 1024 + 1)

    async def download(size: int) -> AsyncGenerator[bytes]:
        downloads.append(size)
        for offset in range(0, len(payload), size):
            yield payload[offset : offset + size]

    part = Part(part_id="f", display_name="note", size=len(payload), digest=hashlib.sha256(payload).hexdigest())
    item = Incoming(OutsideMessage(id="a", writer="one", place="home", topic="t", written_at=time() + 500), Manifest(text="Hi", parts=[part]), {"f": download})
    lantern.incoming.extend([Incoming(item.message.model_copy(update={key: "stranger"}), item.manifest, item.files) for key in ("writer", "place")] + [item, item])
    eventually(lambda: len(lantern.seen) == 4, "read", timeout=5)
    assert lantern.seen == ["dropped", "dropped", "accepted", "accepted"]
    assert downloads == [128 * 1024]
    assert lantern.answers == [None] * 4
    assert mail.channel.dropped("fern") == 2
    reader = Reader("stone", "session", "chat")
    [letter] = mail.waiting(reader)
    assert letter.authority == "owner_word"
    mail.take(reader, letter.letter_id)
    message = Message(id="reply", version=mail.topics.filters(reader, None).version, reply_to=letter.letter_id)
    with mail.topics.send(reader, message, item.manifest) as outgoing:
        outgoing.upload.start("f")
        outgoing.upload.write(payload)
        outgoing.upload.end()
    eventually(lambda: any(d.files and d.files["f"].closed for d in lantern.sent), "file reply", timeout=5)
    assert lantern.chunks == [payload[:-1], payload[-1:]]
    mail.react(reader, letter.letter_id, "👍")
    eventually(lambda: any(d.entry.emoji for d in lantern.sent), "emoji", timeout=5)
    assert {d.entry.command.kind for d in lantern.sent if d.entry.command} == {"mode_update", "topic_add", "menu_update"}
    lantern.fault = "hang"
    mail.outgoing.send_test("fern", "t", "topics")
    eventually(lambda: any(d.manifest and not d.files for d in lantern.sent), "hung delivery", timeout=5)
    assert client.request("DELETE", path, json={"ends": ["t"]}).is_success
    assert lantern.cancelled == {"send"}
    assert not lantern.safe.saved
    assert lantern.folder
    assert not lantern.folder.exists()
    assert not client.get(BASE).json()


@pytest.mark.parametrize("failure", ["missing", "locked"])
def test_delete_without_safe(client: TestClient, channels: ChannelClient, lantern: Lantern, failure: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    connect(client, lantern)
    setattr(lantern.safe, failure, True)
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _: nullcontext(client))
    screen = pages.play(monkeypatch, tmp_path, pages.ENTER + pages.UP * 2 + pages.ENTER + "yes" + pages.ENTER + pages.ESC)
    assert "The key may still be in the safe, so stop it at the provider." in screen
    assert not channels.channels()


def test_refusal_and_hidden_key(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: MailStore = app.state.mail
    mail.catalog.save_topic("fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    message = OutsideMessage(id="one", writer="one", place="home", written_at=lantern.now)
    lantern.incoming.extend(
        [
            Incoming(message.model_copy(update={"topic": "unknown", "writer": "other"}), Manifest(text="Hello")),
            Incoming(message.model_copy(update={"topic": "unknown"}), Manifest(text="Hello")),
            Incoming(message.model_copy(update={"sender": "x" * 257}), Manifest(text="Hello")),
            Incoming(message, Manifest(text="Hello " + lantern.key)),
            Incoming(message, Manifest(text="different")),
        ]
    )
    eventually(lambda: len(lantern.seen) == 5, "receipts", timeout=5)
    assert lantern.seen == ["dropped", "dropped", "dropped", "accepted", "dropped"]
    assert lantern.answers[0] is None
    assert lantern.answers[3] is None
    for index in (1, 2, 4):
        assert lantern.answers[index]
    [letter] = mail.inbox_envelopes()
    check_hidden(lantern, letter.first_line)
    assert letter.first_line == "Hello [hidden]"


def test_slow_read_and_send_survive_a_minute(client: TestClient, lantern: Lantern, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    lantern.fault = "slow"
    connect(client, lantern)
    mail: MailStore = app.state.mail
    mail.catalog.save_topic("fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    mail.outgoing.send_test("fern", None, "simple")
    eventually(lambda: any(d.manifest for d in lantern.sent), "sending", timeout=5)
    loop = lantern.code.get_loop()
    clock = loop.time
    monkeypatch.setattr(loop, "time", lambda: clock() + 65)
    lantern.key = token_hex(16)
    session = confirm(client, lantern, replace=True)
    assert "could not connect" not in client.get(BASE).text
    assert not lantern.cancelled
    lantern.fault = ""
    assert client.post(PAIR, json={"action": "confirm", "session": session}).is_success
    eventually(lambda: lantern.cancelled == {"read", "send"}, "old calls cancelled", timeout=4)


def test_locked_at_confirmation(client: TestClient, lantern: Lantern) -> None:
    session = confirm(client, lantern)
    lantern.safe.locked = True
    confirm_action = {"action": "confirm", "session": session}
    assert client.post(PAIR, json=confirm_action).json()["step"] == "locked"
    assert not client.get(BASE).json()
    lantern.safe.locked = False
    assert client.post(PAIR, json=confirm_action).json()["step"] == "connected"
    assert client.post(PAIR, json=confirm_action).is_error


def test_orders_and_menu_on_replacement(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: MailStore = app.state.mail
    mail.catalog.save_topic("fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    assert client.patch(BASE + "/fern", json={"menu": {"id": "a", "add": True, "command": "hello", "description": "Hi", "text": "Ready"}}).is_success
    [topic] = mail.catalog.topic_statuses("fern")
    mail.orders.allow("fern", None, topic.revision)
    lantern.now += 100
    lantern.incoming.append(Incoming(OutsideMessage(id="choice", menu="hello", writer="one", place="home", written_at=lantern.now), Manifest(text="")))
    eventually(lambda: lantern.seen, "read menu choice", timeout=4)
    [letter] = mail.inbox_envelopes()
    assert letter.first_line == "Ready"
    assert letter.authority == "order"
    lantern.key = token_hex(16)
    session = confirm(client, lantern, replace=True)
    assert client.post(PAIR, json={"action": "confirm", "session": session}).is_success
    assert mail.inbox_envelopes()[0].authority == "information"
    assert mail.catalog.topic_statuses("fern")[0].orders
    assert mail.catalog.configuration("fern").menu[0].command == "hello"


def test_retry_and_final_failure(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: MailStore = app.state.mail
    mail.catalog.save_topic("fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    lantern.results = [Result(status="retry", retry_at=10), Result(status="failed", reason="unavailable")]
    mail.outgoing.send_test("fern", None, "simple")
    eventually(lambda: any(entry.result and entry.result.status == "retry" for entry in mail.outgoing.pending("fern")), "retry", timeout=5)
    lantern.now = 11
    eventually(lambda: client.get(BASE).json()[0]["failed"], "final failure", timeout=5)
    assert len([d for d in lantern.sent if d.manifest]) == 2


def test_other_channel_runs_during_hung_open(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    lantern.fault = "hang-open"
    connect(client, lantern)
    eventually(lambda: lantern.opened, "part started", timeout=5)
    lantern.fault = ""
    lantern.key = token_hex(16)
    session = confirm(client, lantern, channel="elm")
    assert client.post(PAIR, json={"action": "confirm", "session": session}).is_success
    mail: MailStore = app.state.mail
    mail.catalog.save_topic("elm", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    mail.outgoing.send_test("elm", None, "simple")
    eventually(lambda: any(item.manifest for item in lantern.sent), "other channel delivered", timeout=5)
    assert client.request("DELETE", BASE + "/fern", json={"ends": []}).is_success
    assert len(lantern.safe.saved) == 1


def test_temporary_refusal_keeps_the_cursor(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: MailStore = app.state.mail
    mail.catalog.save_topic("fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    for name in ("one", "two"):
        lantern.incoming.append(Incoming(OutsideMessage(id=name, writer="one", place="home", written_at=lantern.now), Manifest(text=name)))
    eventually(lambda: "could not connect" in client.get(BASE).text, "waiting to retry", timeout=5)
    assert lantern.seen == ["accepted"]
    lantern.now += 61
    eventually(lambda: len(lantern.seen) == 2, "message retried", timeout=5)
    assert len(mail.inbox_envelopes()) == 2
