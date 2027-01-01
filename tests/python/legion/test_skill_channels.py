import asyncio
import hashlib
import io
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Iterator,
    Mapping,
)
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from threading import Event
from time import time
from typing import BinaryIO, ClassVar

import pytest
import test_channel_pages as pages
import test_post_door
from app_fakes import make_link
from channel_program_fixture import MemoryProgram, memory_program
from fake_cli import write_shim
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from legion.host import _skill_runner
from legion.host._channel_client import ChannelClient
from legion.host._post_notices import PostNotices
from legion.host._program_events import ProgramEvents
from legion.host._service_state import ServiceState
from legion.host._skill_inbox import SkillInbox
from legion.services.installation._skill_environment import SkillEnvironment
from legion.services.post.channels import (
    ChannelError,
    Entry,
    KeyRefusedError,
    Message,
    OutsideMessage,
    OutsideReceipt,
    Result,
    SafeLockedError,
    SafeMissingError,
    SkillLibrary,
    Topic,
)
from legion.services.post.letters import (
    Manifest,
    Part,
    PostServices,
    Reader,
)
from legion.services.stores import Stores
from missing_safe import MissingSafe
from post_fixtures import (
    dropped_messages,
    open_test_app,
    open_test_post,
    set_test_topic,
)
from ssh_fake import windows_executable
from waiting import eventually

state = test_post_door.state
client = test_post_door.client
channels = pages.channels
service = pages.service

BASE = "/post/owner/channels"
PAIR = BASE + "/pairing"
API_KEY = "api"
SIGNING_KEY = "signing"


class FileUnavailableError(Exception):
    pass


@dataclass(frozen=True)
class IncomingFile:
    file_id: str
    display_name: str
    download: Callable[[int], AsyncGenerator[bytes]] = field(repr=False)
    type: str = "application/octet-stream"
    voice: bool = False


@dataclass(frozen=True)
class Incoming:
    message: OutsideMessage
    text: str
    files: list[IncomingFile] = field(default_factory=list)


@dataclass(frozen=True)
class Refusal:
    id: str
    writer: str
    place: str
    reason: str


@dataclass(frozen=True)
class Delivery:
    block_bytes: ClassVar[int] = 128 * 1024
    entry: Entry
    manifest: Manifest | None = None
    files: dict[str, BinaryIO] = field(default_factory=dict, repr=False)


class MemorySafe:
    def __init__(self) -> None:
        self.saved: dict[str, str] = {}
        self.locked = False
        self.missing = False
        self.broken = False
        self.saving = Event()
        self.release = Event()
        self.release.set()

    def read(self, reference: str) -> str | None:
        if self.locked:
            raise SafeLockedError
        return self.saved.get(reference)

    def save(self, reference: str, key: str) -> None:
        if self.locked:
            raise SafeLockedError
        self.saving.set()
        if not self.release.wait(5):
            raise TimeoutError
        self.saved[reference] = key

    def delete(self, reference: str) -> None:
        if self.missing:
            raise SafeMissingError
        if self.locked:
            raise SafeLockedError
        if self.broken:
            raise OSError
        self.saved.pop(reference, None)


@dataclass
class Lantern:
    safe: MemorySafe = field(default_factory=MemorySafe)
    key: str = field(default_factory=lambda: token_hex(16), repr=False)
    second: str = field(default="", repr=False)
    paired_options: dict[str, str] = field(default_factory=dict)
    opened_options: dict[str, str] = field(default_factory=dict)
    proofs: dict[str, asyncio.Future[str]] = field(default_factory=dict, repr=False)
    opened_with: dict[str, str] = field(default_factory=dict, repr=False)
    account: str = "light"
    now: float = 1
    results: list[Result] = field(default_factory=list)
    code: asyncio.Future[str] = field(init=False, repr=False)
    incoming: list[Incoming | Refusal] = field(default_factory=list)
    seen: list[str] = field(default_factory=list)
    answers: list[str | None] = field(default_factory=list)
    chunks: list[bytes] = field(default_factory=list)
    cancelled: set[str] = field(default_factory=set)
    sent: list[Delivery] = field(default_factory=list)
    delivered: Event = field(default_factory=Event)
    opened: int = 0
    fault: str = ""
    person: str = "Alex"
    reads: int = 0
    open_blocked: Event = field(default_factory=Event)
    closing: Event = field(default_factory=Event)
    resume: Event = field(default_factory=Event)
    folder: Path | None = None

    def reply(self, code: str) -> None:
        pending = self.proofs.get(code.replace(" ", ""), self.code)
        pending.get_loop().call_soon_threadsafe(pending.set_result, code)


def check_hidden(lantern: Lantern, text: str) -> None:
    if lantern.key in text:
        pytest.fail("The provider key escaped")


class Lamp:
    def __init__(self, server: Lantern) -> None:
        self.server = server
        self.running = False

    async def pair(self, call: Callable[..., Awaitable[object]], data: dict) -> dict:
        key = data["secrets"][API_KEY]
        second = data["secrets"].get(SIGNING_KEY, "")
        if self.server.second and second != self.server.second:
            raise KeyRefusedError
        self.server.paired_options = data["options"]
        if self.server.fault == "pair":
            raise ValueError("address/" + key)
        if self.server.fault == "pair-key":
            raise KeyRefusedError
        if self.server.fault == "busy":
            raise ChannelError("Another  program reads this bot. " + key)
        if "expected_account" in data:
            assert data["expected_account"] == "light"
            return {"account": self.server.account, "address": "@lamp"}
        await call("show", {"text": f"Lamp\x1b[1m {key} {second}"})
        expected = await call("code", {"instructions": "Send this code"})
        assert isinstance(expected, str)
        try:
            while True:
                self.server.code = self.server.proofs[expected] = asyncio.get_running_loop().create_future()
                await call("wait", {"text": "Waiting for the code"})
                received = await self.server.proofs[expected]
                if self.server.fault == "bad-proof" or received.replace(" ", "") == expected:
                    return {"account": self.server.account, "address": "@lamp", "writer": "one", "person": self.server.person, "place": "home", "code": received}
        finally:
            self.server.proofs.pop(expected, None)

    async def open(self, secrets: Mapping[str, str], place: str, folder: Path) -> None:
        self.running = True
        key = secrets[API_KEY]
        self.server.opened_with = dict(secrets)
        self.server.opened += 1
        if self.server.fault == "busy":
            raise ChannelError("Another  program reads this bot. " + key)
        if self.server.fault == "hang-open":
            self.server.open_blocked.set()
            await asyncio.Future()
        if self.server.fault == "refused":
            raise KeyRefusedError(key)
        if self.server.fault == "open" and self.server.opened <= 2:
            raise ValueError("address/" + key)
        self.server.folder = folder
        (folder / "cursor").write_text("0")
        (folder / "downloads").mkdir(exist_ok=True)

    async def close(self) -> None:
        if self.running and self.server.fault == "delayed-close":
            self.server.closing.set()
            await asyncio.to_thread(self.server.resume.wait, 5)

    async def read(self) -> Incoming | Refusal | None:
        self.server.reads += 1
        if self.server.fault == "recover":
            if self.server.reads == 3:
                await asyncio.sleep(2)  # wait-ok: this connection holds longer than the shortened steady time
            raise ValueError
        if self.server.fault in {"offline", "bad-key"} and any(d.manifest for d in self.server.sent):
            raise KeyRefusedError if self.server.fault == "bad-key" else ValueError
        if self.server.fault == "slow":
            try:
                await asyncio.Future()
            finally:
                self.server.cancelled.add("read")
        return self.server.incoming[0] if self.server.incoming else None

    async def acknowledge(self, message: OutsideMessage | Refusal, receipt: OutsideReceipt) -> None:
        self.server.answers.append(receipt.answer)
        self.server.seen.append(receipt.status)
        self.server.incoming.pop(0)

    async def send(self, delivery: Delivery) -> Result:
        self.server.sent.append(delivery)
        if delivery.manifest is not None:
            self.server.delivered.set()
        if self.server.fault == "wrong-result":
            return Result(status="done" if delivery.manifest else "arrived")
        if self.server.fault in {"offline", "bad-key"} and delivery.manifest:
            await asyncio.sleep(0.5)  # wait-ok: reading fails while this delivery runs
        if self.server.fault == "send-refused" and delivery.manifest:
            raise KeyRefusedError
        for stream in delivery.files.values():
            while chunk := await asyncio.to_thread(stream.read, delivery.block_bytes):
                self.server.chunks.append(chunk)
        if delivery.entry.kind == "message" and (self.server.fault in {"hang", "slow"} or delivery.entry.topic == "slow"):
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


class LampProgram(MemoryProgram):
    def __init__(self, lamp: Lamp, source: asyncio.StreamReader, write: Callable[[bytes], None]) -> None:
        super().__init__(source, write)
        self.lamp = lamp

    async def close(self) -> None:
        await self.lamp.close()

    async def request(self, name: str, data: dict | None = None, paths: list[dict] | None = None) -> object:
        reply = await self.call(name, data, paths)
        assert isinstance(reply, dict)
        if "error" in reply:
            raise ChannelError(reply["error"]["code"])
        return reply["result"]

    @staticmethod
    def error(error: Exception) -> dict:
        if isinstance(error, KeyRefusedError):
            return {"code": "key", "detail": ""}
        if isinstance(error, ChannelError):
            return {"code": "channel", "detail": str(error)}
        return {"code": "connection", "detail": ""}

    async def answer(self, frame: dict) -> None:
        name, data = frame["call"], frame["data"]
        try:
            if name == "pair":
                result = await self.lamp.pair(self.request, data)
            elif name == "open":
                self.lamp.server.opened_options = data["options"]
                await self.lamp.open(data["secrets"], data["place"], Path(data["folder"]))
                self.start(self.read(data))
                result = None
            else:
                result = await self.entry(data, frame.get("paths", []))
            self.send({"id": frame["id"], "result": result})
        except Exception as error:
            self.send({"id": frame["id"], "error": self.error(error)})

    async def read(self, data: dict) -> None:
        healthy = False
        try:
            while True:
                item = await self.lamp.read()
                if not healthy:
                    await self.request("channel")
                    healthy = True
                if item is None:
                    await asyncio.sleep(0.1)  # wait-ok: simulate provider long polling
                    continue
                if isinstance(item, Refusal):
                    if item.writer == data["writer"] and item.place == data["place"]:
                        await self.lamp.acknowledge(item, OutsideReceipt(status="dropped", answer=item.reason))
                        continue
                    item = Incoming(OutsideMessage(id=item.id, writer=item.writer, place=item.place, written_at=1), "")
                with TemporaryDirectory(dir=Path(data["folder"]) / "downloads") as temp:
                    try:
                        result = await self.letter(item, data, Path(temp))
                    except FileUnavailableError:
                        result = OutsideReceipt(status="dropped", answer="This file is no longer available.")
                await self.lamp.acknowledge(item.message, result)
        except Exception as error:
            await self.request("problem", self.error(error))

    async def letter(self, item: Incoming, data: dict, temp: Path) -> OutsideReceipt:
        parts, paths = [], []
        if item.message.writer == data["writer"] and item.message.place == data["place"]:
            for index, file in enumerate(item.files):
                path = temp / str(index)
                with path.open("wb") as out:
                    async for block in file.download(Delivery.block_bytes):
                        out.write(block)
                payload = path.read_bytes()
                parts.append({"part_id": file.file_id, "display_name": file.display_name, "type": file.type, "voice": file.voice, "size": len(payload), "digest": hashlib.sha256(payload).hexdigest()})
                paths.append({"id": file.file_id, "path": str(path)})
        wire = item.message.model_dump(mode="json", exclude_unset=True)
        wire["manifest"] = {"text": item.text, "parts": parts}
        while True:
            try:
                return OutsideReceipt.model_validate(await self.request("letter", wire, paths))
            except ChannelError as error:
                if str(error) != "rate":
                    raise
                await asyncio.sleep(0.1)  # wait-ok: retry a rate refusal

    async def entry(self, data: dict, paths: list[dict]) -> dict:
        raw = dict(data)
        if kind := raw.pop("command", None):
            command = {name: raw.pop(name) for name in ("mode", "name", "items") if name in raw}
            raw["command"] = dict(command, kind=kind, topic=raw.get("topic"))
        text = raw.pop("text", None)
        raw.pop("files", None)
        raw.setdefault("topic", None)
        with ExitStack() as opened:
            files: dict[str, BinaryIO] = {}
            for item in paths:
                content = await asyncio.to_thread(Path(item["path"]).read_bytes)
                files[item["id"]] = opened.enter_context(io.BytesIO(content))
            result = await self.lamp.send(Delivery(Entry.model_validate(raw), Manifest(text=text) if text is not None else None, files))
            return result.model_dump(mode="json")


def lantern_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            API_KEY: {"type": "string", "title": "Lantern key", "description": "Paste the key", "writeOnly": True, "pattern": "^[a-z0-9]{32}$"},
            "region": {"type": "string", "title": "Region", "description": "Choose where the light is", "enum": ["river", "quill"], "default": "river"},
            "tenant": {"type": "string", "title": "Tenant", "description": "Enter your workspace", "pattern": "^[a-z]+$"},
        },
        "required": [API_KEY],
    }


@pytest.mark.parametrize("default", ["", "example"])
@pytest.mark.usefixtures("lantern")
def test_hidden_channel_fields_reject_defaults(tmp_path: Path, default: str) -> None:
    schema = lantern_schema()
    schema["properties"][API_KEY].pop("pattern")
    schema["properties"][API_KEY]["default"] = default
    path = tmp_path / "skills/legion-lantern/lamp/options.schema.json"
    path.write_text(json.dumps(schema))
    assert SkillLibrary(tmp_path).kinds()["lantern"].schema_error == "Legion could not read this channel's options."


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
                "program": "lamp",
                "options": "options.schema.json",
                "capabilities": {"toLegion": ["text", "files", "menu"], "fromLegion": ["text", "files", "emojis"], "modes": ["topics", "simple"]},
            }
        )
    )
    package = folder / "lamp"
    package.mkdir()
    (package / "__main__.py").touch()
    (package / "options.schema.json").write_text(json.dumps(lantern_schema()))
    memory_program(monkeypatch, lambda source, write: LampProgram(Lamp(server), source, write).run())
    return server


@pytest.fixture
def events() -> ProgramEvents:
    return ProgramEvents()


@pytest.fixture
def app(tmp_path: Path, state: ServiceState, lantern: Lantern, events: ProgramEvents) -> Iterator[FastAPI]:
    stores = Stores(tmp_path)
    with (
        open_test_post(tmp_path, session_exists=lambda _: True, clock=lambda: lantern.now, entries_ready=events.signal, messages_per_minute=1) as mail,
        open_test_app(
            state,
            lambda: None,
            stores,
            mail,
            events,
            library=SkillLibrary(tmp_path),
            safe=lantern.safe,
            clock=lambda: lantern.now,
            notices=PostNotices(stores.sessions, lambda *_: False, lambda _: True),
        ) as app,
    ):
        app.state.mail = mail
        yield app


def poll(client: TestClient, session: str, step: str) -> dict:
    def read() -> dict:
        page = client.post(PAIR, json={"action": "poll", "session": session}).json()
        return page if page.get("step") == step else {}

    return eventually(read, step, timeout=4)


def begin(client: TestClient, lantern: Lantern, *, channel: str = "fern") -> dict:
    start = client.post(PAIR, json={"action": "start", "kind": "lantern", "name": channel, "values": {API_KEY: lantern.key}}).raise_for_status().json()
    assert "id" not in start
    session = start["session"]
    if lantern.fault in {"pair", "pair-key", "busy"}:
        return poll(client, session, "error")
    page = poll(client, session, "wait")
    if not page["code"]:
        page = eventually(lambda: value if (value := poll(client, session, "wait"))["code"] else {}, "code", timeout=4)
    check_hidden(lantern, str(page))
    return page


def confirm(client: TestClient, lantern: Lantern, *, channel: str = "fern") -> str:
    page = begin(client, lantern, channel=channel)
    lantern.reply(page["code"])
    session = page["session"]
    assert poll(client, session, "confirm")["person"] == "Alex (one)"
    return session


def connect(client: TestClient, lantern: Lantern) -> None:
    session = confirm(client, lantern)
    assert client.get(BASE).json() == []
    assert not lantern.safe.saved
    page = client.post(PAIR, json={"action": "confirm", "session": session}).json()
    assert (page["step"], page["id"]) == ("connected", "fern")


def edit(client: TestClient, field: str, value: str) -> Response:
    return client.patch(BASE + "/fern/options", json={"field": field, "value": value})


def test_missing_safe_and_old_skill(tmp_path: Path, state: ServiceState, lantern: Lantern) -> None:
    old = tmp_path / "skills" / "legion-existing"
    old.mkdir()
    (old / "channel.json").write_text('{"schemaVersion":1,"id":"existing"}')
    (old / "SKILL.md").write_text("Existing")
    assert list(SkillLibrary(tmp_path).kinds()) == ["lantern"]
    assert not lantern.safe.saved
    stores = Stores(tmp_path)
    with (
        open_test_post(tmp_path, session_exists=lambda _: True) as mail,
        open_test_app(state, lambda: None, stores, mail, library=SkillLibrary(tmp_path), safe=MissingSafe()) as app,
        TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client,
    ):
        assert client.get(BASE + "/kinds", headers={"legion-call-id": "guardian"}).status_code == 403
        assert client.post(PAIR, headers={"legion-call-id": "guardian"}, json={"action": "start"}).status_code == 403
        session = client.post(PAIR, json={"action": "start", "kind": "lantern", "name": "fern", "values": {API_KEY: lantern.key}}).json()["session"]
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
        lantern.reply("invalid" if case == "wrong" or page["code"] == poll(client, session, "wait")["code"] else page["code"])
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


def set_packages(home: Path, *packages: str) -> None:
    manifest = home / "skills/legion-lantern/channel.json"
    data = json.loads(manifest.read_text())
    manifest.write_text(json.dumps(dict(data, dependencies=list(packages))))


@pytest.fixture
def fake_package_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "bin"
    folder.mkdir()
    script = Path(__file__).with_name("fake_uv.py")
    if sys.platform == "win32":
        windows_executable(folder / "uv.exe", [sys.executable, str(script), "uv"])
        monkeypatch.setenv("PYTHONPATH", str(script.parent))
    else:
        write_shim(folder, "uv", script)
    monkeypatch.setenv("PATH", str(folder), prepend=os.pathsep)
    return folder


@pytest.mark.parametrize("damaged", [False, True], ids=["interrupted-cleanup", "damaged-kept"])
def test_cleanup_unpublishes_environments(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damaged: bool) -> None:
    environment = SkillEnvironment(tmp_path)
    pins = ["lamp-core==1.0"]
    folder = environment.folder("lantern", pins)
    python = folder / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    python.parent.mkdir(parents=True)
    payload = folder / "package-files"
    payload.touch()
    if damaged:
        environment.clean({folder})
        assert not folder.exists()
        return

    def interrupted(path: Path) -> None:
        [file] = path.rglob(payload.name)
        file.unlink()
        raise PermissionError

    python.touch()
    assert environment.installed("lantern", pins) == str(python)

    def in_use(_folder: Path, _target: Path) -> Path:
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", in_use)
        environment.clean(set())
    assert payload.is_file()
    assert environment.installed("lantern", pins) == str(python)

    with monkeypatch.context() as patch:
        patch.setattr(shutil, "rmtree", interrupted)
        environment.clean(set())
    assert environment.installed("lantern", pins) is None
    [leftover] = folder.parent.iterdir()
    assert leftover.name.startswith(".")
    environment.clean(set())
    assert leftover.exists()
    yesterday = time() - 86401
    os.utime(leftover, (yesterday, yesterday))
    environment.clean(set())
    assert not leftover.exists()


@pytest.mark.parametrize(
    ("packages", "diagnostic", "reason"),
    [
        ("none", "", ""),
        ("yes", "", ""),
        ("no", "", ""),
        ("many", "", ""),
        ("missing", "", "uv is missing. Install uv to use packages."),
        ("failure", "failed to fetch", "uv could not reach the package source."),
        ("failure", "no solution found", "A listed version was not found, or the versions do not fit together."),
        ("failure", "failed to build", "uv could not build a package. Check that its build tools are installed."),
        ("failure", "no solution found\nfailed to download and build", "uv could not build a package. Check that its build tools are installed."),
        ("failure", "disk full", "uv exited with code 1. Run uv by hand to see the reason."),
    ],
    ids=["none", "yes", "no", "many", "missing", "source", "version", "build", "build-tools", "other"],
)
def test_pages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    channels: ChannelClient,
    lantern: Lantern,
    client: TestClient,
    fake_package_uv: Path,
    caplog: pytest.LogCaptureFixture,
    packages: str,
    diagnostic: str,
    reason: str,
) -> None:
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _: nullcontext(client))
    release = fake_package_uv / "release"
    pins = [*(f"lamp-part-{index:02}==1.0" for index in range(29)), "zz-optional-rendering-extension==2.8"] if packages == "many" else []
    if packages != "none":
        set_packages(tmp_path, "lamp-core==1.0", *pins)
        monkeypatch.setenv("FAKE_UV_PACKAGE_RELEASE", str(release))
    if diagnostic:
        monkeypatch.setenv("FAKE_UV_PACKAGE_FAIL", diagnostic)
    if packages == "missing":
        monkeypatch.setenv("PATH", str(tmp_path))
        monkeypatch.delenv("UV_INSTALL_DIR", raising=False)
        monkeypatch.delenv("XDG_BIN_HOME", raising=False)

    def act(screen: pages.Screen) -> None:
        screen.step(pages.ENTER, "Lantern")
        screen.step(pages.ENTER, "Lantern key")
        assert "Name" in screen.output.getvalue()
        assert not re.search(r"\bID\b", screen.output.getvalue())
        screen.step(pages.ENTER + "  " + pages.ENTER, "Enter a name")
        screen.step("\x15Fern_🪴" + pages.ENTER, "Choose where the light is")
        first = screen.output.getvalue()
        assert first.index("How this channel is shown in Legion") < first.index("Paste the key") < first.index("Choose where the light is") < first.index("Enter your workspace")
        for value in ("required", "river", "none"):
            assert value in first
        screen.step(pages.DOWN * 4 + pages.ENTER, "Enter Lantern key")
        screen.step(pages.ENTER, "Continue")
        if packages == "none":
            screen.step("wrong" + pages.ENTER, "Lantern key is in the wrong format")
            screen.press("\x15")
        screen.step(lantern.key + pages.ENTER, "Actions")
        if packages == "none":
            screen.step(pages.DOWN + pages.ENTER, "quill")
            screen.step(pages.DOWN + pages.ENTER, "quill")
            screen.step(pages.DOWN + pages.ENTER, "Continue")
            screen.step("lantern" + pages.ENTER, "Actions")
            lantern.fault = "pair-key"
            screen.step(pages.DOWN + pages.ENTER, "The key was refused")
            assert "quill" in screen.output.getvalue()
            lantern.fault = ""
            screen.press(pages.ENTER)
        else:
            screen.press(pages.DOWN * 3 + pages.ENTER)
        if packages != "none":
            screen.see("lamp-core==1.0")
            assert not (tmp_path / ".legion" / "packages").exists()
            assert not lantern.safe.saved
            if packages == "many":
                screen.see("uv also installs the packages that these need.")
                screen.see("[PgUp]/[PgDn] Scroll")
                assert pins[-1] not in screen.output.getvalue()
                screen.step("\x1b[6~" * 3, pins[-1])
            assert "Yes" in screen.output.getvalue()
            assert "No" in screen.output.getvalue()
            if packages in {"no", "many"}:
                screen.step(pages.DOWN + pages.ENTER, "Connect a channel")
                screen.press(pages.ESC * 2)
                return
            screen.press(pages.ENTER)
            if packages != "missing":
                screen.see("Installing packages…")
                release.touch()
            if reason:
                screen.see(f"Could not install the packages. {reason}" if diagnostic else reason)
                screen.press(pages.ESC * 2)
                return
        screen.see("Send this code")
        assert "  Send this code" in screen.output.getvalue()
        lantern.reply(re.findall(r"[0-9]{3} [0-9]{3}", screen.output.getvalue())[-1])
        screen.see("Is this you?")
        screen.step(pages.DOWN + pages.ENTER, "Send this code")
        assert not channels.channels()
        assert not lantern.safe.saved
        lantern.reply(re.findall(r"[0-9]{3} [0-9]{3}", screen.output.getvalue())[-1])
        screen.see("Is this you?")
        screen.step(pages.ENTER, "What is it for?")
        screen.step(pages.ESC, "Connected Fern_🪴")
        screen.press(pages.ESC)

    screen = pages.drive(monkeypatch, tmp_path, act, size=[80, 24] if packages == "many" else [120, 60])
    check_hidden(lantern, screen)
    assert "private-diagnostic" not in screen
    assert "private-diagnostic" not in caplog.text
    if packages == "none":
        assert lantern.paired_options == {"region": "quill", "tenant": "lantern"}
        eventually(lambda: lantern.opened_options == lantern.paired_options, "saved options opened")
        assert pages.found(channels).channel.options == lantern.paired_options
        [entry] = lantern.safe.saved.values()
        assert list(json.loads(entry)) == [API_KEY]
    if packages in {"none", "yes"}:
        assert pages.found(channels).kind == "lantern"
        assert pages.found(channels).channel.name == "Fern_🪴"
    else:
        assert not channels.channels()
        assert not lantern.safe.saved
        assert not list((tmp_path / ".legion" / "packages").rglob("installed"))


@pytest.mark.integration
def test_connected_channel_installs_an_updated_list(lantern: Lantern, app: FastAPI, state: ServiceState, tmp_path: Path, fake_package_uv: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def service_client() -> TestClient:
        return TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization})

    def installed() -> list[Path]:
        return list((tmp_path / ".legion" / "packages").rglob("installed"))

    with service_client() as client:
        connect(client, lantern)
        eventually(lambda: lantern.opened == 1, "first connection")
    set_packages(tmp_path, "lamp-core==1.0")
    with service_client() as client:
        eventually(lambda: lantern.opened == 2, "connect with the first package list")
        [first] = installed()
        assert first.read_text() == "lamp-core==1.0"

    set_packages(tmp_path, "lamp-core==2.0")
    release = fake_package_uv / "release"
    monkeypatch.setenv("FAKE_UV_PACKAGE_RELEASE", str(release))
    with service_client() as client:
        eventually(lambda: "Installing packages…" in client.get(BASE).text, "install status")
        eventually(lambda: list((tmp_path / ".legion" / "packages").rglob("installing")), "uv started")
        assert client.post("/post/owner/inbox", json={"action": "list"}).is_success
        assert not first.exists()
        assert lantern.opened == 2
    assert not installed()
    assert not list((tmp_path / ".legion" / "packages").rglob("installing"))

    release.touch()
    monkeypatch.setenv("FAKE_UV_PACKAGE_FAIL", "failed to fetch")
    with service_client() as client:
        failure = "Could not install the packages. uv could not reach the package source."
        eventually(lambda: failure in client.get(BASE).text, "lost connection with the install reason")
        assert lantern.opened == 2
    monkeypatch.delenv("FAKE_UV_PACKAGE_FAIL")
    with service_client() as client:
        eventually(lambda: lantern.opened == 3, "connect with the updated packages")
        [second] = installed()
        assert second.read_text() == "lamp-core==2.0"


def test_start_refreshes_the_bot_menu(lantern: Lantern, app: FastAPI, state: ServiceState) -> None:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
        connect(client, lantern)
        assert client.patch(BASE + "/fern", json={"menu": {"id": "status", "add": True, "command": "status"}}).is_success
        mail: PostServices = app.state.mail
        eventually(lambda: not mail.queue.pending("fern"), "initial entries settled")
    lantern.sent.clear()

    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}):
        [update] = eventually(lambda: [d.entry.command for d in lantern.sent if d.entry.command and d.entry.command.kind == "menu_update"], "menu refresh at startup", timeout=5)
        assert update.items is not None
        assert [item.name for item in update.items] == ["status", "dashboard"]


def test_safe_restart_and_refusal(lantern: Lantern, app: FastAPI, state: ServiceState) -> None:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
        connect(client, lantern)
        eventually(lambda: lantern.opened, "opened", timeout=4)
        mail: PostServices = app.state.mail
        set_test_topic(mail, "fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
        lantern.fault = "hang"
        mail.queue.send_test("fern", None, "simple")
        eventually(lambda: any(d.manifest for d in lantern.sent), "handed", timeout=5)
    lantern.safe.locked = True
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as resumed:
        eventually(lambda: "Waiting for the safe" in resumed.get(BASE).text, "locked", timeout=4)
        assert resumed.get(BASE).json()[0]["unconfirmed"]
        lantern.fault = "refused"
        lantern.safe.locked = False
        eventually(lambda: "key was refused" in resumed.get(BASE).text, "refused", timeout=4)


@pytest.mark.parametrize("damage", ["intact", "missing", "invalid json", "wrong shape"])
def test_change_one_of_two_secrets(client: TestClient, lantern: Lantern, tmp_path: Path, damage: str) -> None:
    lantern.second = token_hex(16)

    schema = lantern_schema()
    schema["properties"][SIGNING_KEY] = {"type": "string", "title": "Lantern signing key", "writeOnly": True}
    schema["required"].append(SIGNING_KEY)
    (tmp_path / "skills/legion-lantern/lamp/options.schema.json").write_text(json.dumps(schema))

    values = {API_KEY: lantern.key, SIGNING_KEY: lantern.second}
    start = client.post(PAIR, json={"action": "start", "kind": "lantern", "name": "fern", "values": values}).raise_for_status().json()
    session = start["session"]
    page = eventually(lambda: page if (page := poll(client, session, "wait"))["code"] else {}, "code")
    lantern.reply(page["code"])
    poll(client, session, "confirm")
    assert client.post(PAIR, json={"action": "confirm", "session": session}).json()["step"] == "connected"
    response = client.get(BASE)
    if any(value in response.text for value in values.values()):
        pytest.fail("A provider secret escaped")
    [overview] = response.json()
    assert set(overview["channel"]["binding"]["hidden_fields"]) == {API_KEY, SIGNING_KEY}
    lantern.key = token_hex(16)
    if damage != "intact":
        if damage == "missing":
            lantern.safe.saved.clear()
        else:
            reference = next(iter(lantern.safe.saved))
            lantern.safe.saved[reference] = "{" if damage == "invalid json" else "[]"
        lantern.fault = "pair"
        assert edit(client, API_KEY, lantern.key).raise_for_status().json() == "Enter Lantern signing key"
        assert client.get(BASE).json()[0]["channel"]["binding"]["hidden_fields"] == [API_KEY]
        eventually(lambda: "The key was refused" in client.get(BASE).text, "waiting for the other required key")
        lantern.fault = ""
        assert edit(client, SIGNING_KEY, lantern.second).raise_for_status().json() == ""
    else:
        assert edit(client, API_KEY, lantern.key).raise_for_status().json() == ""
    expected = {API_KEY: lantern.key, SIGNING_KEY: lantern.second}
    eventually(lambda: lantern.opened_with == expected, "both secrets used to open")
    required = edit(client, SIGNING_KEY, "")
    assert required.status_code == 400
    assert "Enter Lantern signing key" in required.text


def test_connection_errors_and_another_account(client: TestClient, lantern: Lantern, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    retry = Event()
    open_lamp = Lamp.open

    async def open_after_status(lamp: Lamp, secrets: Mapping[str, str], place: str, folder: Path) -> None:
        if lamp.server.opened == 1:
            await asyncio.to_thread(eventually, retry.is_set, "permission for the second connection attempt")
        await open_lamp(lamp, secrets, place, folder)

    monkeypatch.setattr(Lamp, "open", open_after_status)
    lantern.fault = "pair"
    page = begin(client, lantern)
    check_hidden(lantern, str(page))
    lantern.fault = "open"
    connect(client, lantern)
    try:
        eventually(lambda: any("fern" in line and "ConnectionError" in line for line in caplog.messages), "first connection failure")
        assert client.get("/status").json()["channels"][0]["state"] == "Connecting"
    finally:
        retry.set()
    eventually(lambda: client.get("/status").json()["channels"][0]["state"] == "The channel could not connect. Try again.", "repeated connection failure")
    eventually(lambda: lantern.opened == 3, "retry", timeout=6)
    check_hidden(lantern, caplog.text + client.get(BASE).text)
    assert sum("fern" in line and "ConnectionError" in line for line in caplog.messages) == 1
    assert "address/" not in caplog.text
    lantern.account = "other"
    lantern.key = token_hex(16)
    refused = edit(client, API_KEY, lantern.key)
    assert refused.is_error
    assert "This belongs to another account. Connect a new channel for it." in refused.text


@pytest.mark.usefixtures("channels")
def test_key_change_warns_when_the_old_key_stays_in_the_safe(client: TestClient, lantern: Lantern, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    connect(client, lantern)
    lantern.safe.broken = True
    lantern.key = token_hex(16)
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _: nullcontext(client))

    def change(screen: pages.Screen) -> None:
        screen.step(pages.ENTER, "Options")
        screen.see("Delete this channel")
        drawing = screen.output.getvalue()
        assert "Change the key" not in drawing
        plain_drawing = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", drawing).replace("\r", "")
        assert re.search(r"Delete this channel\n\n─+\n  Back", plain_drawing)
        for text in ("Lantern key", "••••••••••••", "Paste the key", "Region", "river", "Tenant", "none"):
            assert text in drawing
        screen.step(pages.DOWN * 4 + pages.ENTER, "Continue")
        screen.step(pages.ENTER, "Enter Lantern key")
        lantern.fault = "pair-key"
        screen.step(lantern.key + pages.ENTER, "The key was refused. Check Options.")
        lantern.fault = ""
        screen.step(pages.ENTER, "Continue")
        screen.step(lantern.key + pages.ENTER, "The key may still be in the safe, so stop it at the provider.")
        assert "Your code" not in screen.output.getvalue()
        screen.press(pages.ESC + pages.ESC)

    check_hidden(lantern, pages.drive(monkeypatch, tmp_path, change))
    eventually(lambda: lantern.opened_with.get(API_KEY) == lantern.key, "new key in use", timeout=4)


def test_letters_and_commands(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    # The file contains this same run of bytes and must arrive unchanged.
    lantern.key = "x" * 32
    connect(client, lantern)
    mail: PostServices = app.state.mail
    path = BASE + "/fern"
    assert client.patch(path, json={"capability": {"group": "incoming", "value": "text", "on": False}}).status_code == 403
    assert client.patch(path, json={"mode": "topics"}).is_success
    set_test_topic(mail, "fern", Topic(id="t", name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    assert client.patch(path, json={"menu": {"id": "a", "add": True, "command": "hello", "description": "Hi", "text": "Hi"}}).is_success
    downloads = []
    payload = b"x" * (128 * 1024 + 1)

    async def download(size: int) -> AsyncGenerator[bytes]:
        downloads.append(size)
        for offset in range(0, len(payload), size):
            yield payload[offset : offset + size]

    part = Part(part_id="f", display_name="note", size=len(payload), digest=hashlib.sha256(payload).hexdigest())
    item = Incoming(OutsideMessage(id="a", writer="one", place="home", topic="t", written_at=time() + 500), "Hi", [IncomingFile("remote-id", "note" * 100, download)])
    lantern.incoming.extend([Incoming(item.message.model_copy(update={key: "stranger"}), item.text, item.files) for key in ("writer", "place")] + [item, item])
    eventually(lambda: len(lantern.seen) == 4, "read", timeout=5)
    assert lantern.seen == ["dropped", "dropped", "accepted", "accepted"]
    assert downloads == [128 * 1024] * 2
    assert lantern.answers == [None] * 4
    lantern.incoming.append(Incoming(item.message, item.text, [IncomingFile("other-id", "note", download)]))
    eventually(lambda: len(lantern.seen) == 5, "different file refused", timeout=4)
    assert lantern.seen[-1] == "dropped"
    assert len(downloads) == 3
    assert dropped_messages(mail, "fern") == 2
    reader = Reader("stone", "session", "chat")
    [letter] = mail.letters.waiting(reader)
    assert letter.authority == "owner_word"
    stored = mail.letters.take(reader, letter.letter_id).manifest.parts[0]
    assert stored.size == len(payload)
    assert stored.digest == part.digest
    assert stored.display_name
    assert len(stored.display_name) <= 256
    message = Message(id="reply", reply_to=letter.letter_id)
    with mail.topic_post.send(reader, message, Manifest(text="Hi", parts=[part])) as outgoing:
        outgoing.upload.start("f")
        outgoing.upload.write(payload)
        outgoing.upload.end()
    eventually(lambda: any(d.files and d.files["f"].closed for d in lantern.sent), "file reply", timeout=5)
    assert lantern.chunks == [payload[:-1], payload[-1:]]
    lantern.fault = "wrong-result"
    mail.letters.react(reader, letter.letter_id, "👍")
    eventually(lambda: any(item["kind"] == "reaction" for item in client.get(BASE).json()[0]["failed"]), "failed emoji", timeout=5)
    assert {d.entry.command.kind for d in lantern.sent if d.entry.command} == {"mode_update", "topic_add", "menu_update"}
    lantern.fault = "hang"
    mail.queue.send_test("fern", "t", "topics")
    eventually(lambda: any(d.manifest and not d.files for d in lantern.sent), "hung delivery", timeout=5)
    assert client.request("DELETE", path, json={"ends": ["t"]}).is_success
    assert lantern.cancelled == {"send"}
    assert not lantern.safe.saved
    assert lantern.folder
    assert not lantern.folder.exists()
    assert not client.get(BASE).json()


@pytest.mark.parametrize("failure", ["missing", "locked", "broken"])
def test_delete_without_safe(client: TestClient, channels: ChannelClient, lantern: Lantern, failure: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    connect(client, lantern)
    setattr(lantern.safe, failure, True)
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _: nullcontext(client))
    screen = pages.play(monkeypatch, tmp_path, pages.ENTER + pages.UP * 2 + pages.ENTER + "yes" + pages.ENTER + pages.ESC)
    assert "The key may still be in the safe, so stop it at the provider." in screen
    assert not channels.channels()


def test_refusal_and_hidden_key(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: PostServices = app.state.mail
    set_test_topic(mail, "fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    message = OutsideMessage(id="one", writer="one", place="home", written_at=lantern.now)
    lantern.incoming.extend(
        [
            Incoming(message.model_copy(update={"id": "x" * 257, "writer": "other"}), "Hello"),
            Incoming(message.model_copy(update={"topic": "unknown"}), "Hello"),
            Incoming(message.model_copy(update={"sender": "x" * 257}), "Hello"),
            Incoming(message.model_copy(update={"edits": lantern.key}), "Hello"),
            Incoming(message, "Hello " + lantern.key),
            Incoming(message, "different"),
        ]
    )
    eventually(lambda: len(lantern.seen) == 6, "receipts", timeout=5)
    assert lantern.seen == ["dropped", "dropped", "dropped", "dropped", "accepted", "dropped"]
    assert lantern.answers[0] is None
    assert dropped_messages(mail, "fern") == 1
    assert lantern.answers[4] is None
    for index in (1, 2, 3, 5):
        assert lantern.answers[index]
    [letter] = mail.inbox.envelopes()
    check_hidden(lantern, letter.first_line)
    assert letter.first_line == "Hello [hidden]"


def test_slow_read_and_send_survive_a_minute(client: TestClient, lantern: Lantern, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    lantern.fault = "slow"
    connect(client, lantern)
    mail: PostServices = app.state.mail
    set_test_topic(mail, "fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    mail.queue.send_test("fern", None, "simple")
    eventually(lambda: any(d.manifest for d in lantern.sent), "sending", timeout=5)
    loop = lantern.code.get_loop()
    clock = loop.time
    monkeypatch.setattr(loop, "time", lambda: clock() + 65)
    lantern.key = token_hex(16)
    assert edit(client, API_KEY, lantern.key).is_success
    assert "could not connect" not in client.get(BASE).text
    assert lantern.cancelled == {"read", "send"}
    lantern.fault = ""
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
    mail: PostServices = app.state.mail
    set_test_topic(mail, "fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    assert client.patch(BASE + "/fern", json={"menu": {"id": "a", "add": True, "command": "hello", "description": "Hi", "text": "Ready"}}).is_success
    [topic] = mail.topics.topic_statuses("fern")
    mail.orders.allow("fern", None, topic.revision)
    lantern.now += 100
    lantern.incoming.append(Incoming(OutsideMessage(id="choice", menu="hello", writer="one", place="home", written_at=lantern.now), ""))
    eventually(lambda: lantern.seen, "read menu choice", timeout=4)
    [letter] = mail.inbox.envelopes()
    assert letter.first_line == "Ready"
    assert letter.authority == "order"
    lantern.key = token_hex(16)
    assert edit(client, "tenant", "new").is_success
    assert mail.inbox.envelopes()[0].authority == "order"
    assert edit(client, API_KEY, lantern.key).is_success
    assert mail.inbox.envelopes()[0].authority == "information"
    assert mail.topics.topic_statuses("fern")[0].orders
    assert mail.channels.configuration("fern").menu[0].command == "hello"
    report = Incoming(OutsideMessage(id="report", writer="one", place="home", written_at=lantern.now), "/status")
    mail.channel.messages_per_minute = 60
    lantern.incoming.extend([report, report])
    eventually(lambda: len(lantern.seen) == 3, "both report receipts")
    eventually(lambda: any(item.manifest for item in lantern.sent), "one report delivered")
    assert sum(item.manifest is not None for item in lantern.sent) == 1


def test_idle_channel_waits_for_new_entries(client: TestClient, lantern: Lantern, app: FastAPI, tmp_path: Path) -> None:
    mail: PostServices = app.state.mail
    connect(client, lantern)
    talk(mail)
    eventually(lambda: not mail.queue.pending("fern"), "initial entries settled", timeout=4)
    reads = lantern.reads
    eventually(lambda: lantern.reads >= reads + 2, "channel idle", timeout=4)
    database = next(tmp_path.rglob("index.sqlite3"))
    contents = database.read_bytes()
    modified = database.stat().st_mtime_ns
    mail.maintain()
    assert database.read_bytes() == contents
    assert database.stat().st_mtime_ns == modified
    mail.queue.send_test("fern", None, "simple")
    assert lantern.delivered.wait(0.75)  # wait-ok: delivery must wake before the periodic sweep


def test_stopping_events_releases_the_wait_for_an_idle_channel(client: TestClient, lantern: Lantern, events: ProgramEvents) -> None:
    connect(client, lantern)
    eventually(lambda: lantern.reads >= 2, "idle channel", timeout=4)

    def stop() -> None:
        waiting = events.change("fern")
        events.stop()
        assert waiting.is_set()
        assert not events.change("fern").is_set()

    assert client.portal is not None
    client.portal.call(stop)


def test_retry_and_final_failure(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: PostServices = app.state.mail
    set_test_topic(mail, "fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    lantern.results = [Result(status="retry", retry_at=10), Result(status="failed", reason="unavailable")]
    mail.queue.send_test("fern", None, "simple")
    eventually(lambda: any(entry.result and entry.result.status == "retry" for entry in mail.queue.pending("fern")), "retry", timeout=5)
    lantern.now = 11
    mail.maintain()
    eventually(lambda: client.get(BASE).json()[0]["failed"], "final failure", timeout=5)
    assert len([d for d in lantern.sent if d.manifest]) == 2


def test_other_channel_runs_during_hung_open(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    lantern.fault = "hang-open"
    connect(client, lantern)
    eventually(lantern.open_blocked.is_set, "original connection blocked in open", timeout=5)
    lantern.fault = ""
    lantern.key = token_hex(16)
    session = confirm(client, lantern, channel="elm")
    assert client.post(PAIR, json={"action": "confirm", "session": session}).is_success
    mail: PostServices = app.state.mail
    set_test_topic(mail, "elm", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    mail.queue.send_test("elm", None, "simple")
    eventually(lambda: any(item.manifest for item in lantern.sent), "other channel delivered", timeout=5)
    assert client.request("DELETE", BASE + "/fern", json={"ends": []}).is_success
    assert len(lantern.safe.saved) == 1


def test_temporary_refusal_keeps_the_cursor(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: PostServices = app.state.mail
    set_test_topic(mail, "fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"stone"})))
    for name in ("one", "two"):
        lantern.incoming.append(Incoming(OutsideMessage(id=name, writer="one", place="home", written_at=lantern.now), name))
    eventually(lambda: lantern.seen, "first message", timeout=4)
    mail.queue.send_test("fern", None, "simple")
    eventually(lambda: any(d.manifest for d in lantern.sent), "sending continues", timeout=4)
    assert lantern.opened == 1
    assert lantern.seen == ["accepted"]
    lantern.now += 61
    eventually(lambda: len(lantern.seen) == 2, "message retried", timeout=5)
    assert len(mail.inbox.envelopes()) == 2


def talk(mail: PostServices, topic: str | None = None) -> None:
    set_test_topic(mail, "fern", Topic(id=topic, name="Talk", purpose="talk", guardians=frozenset({"stone"})))


@pytest.mark.parametrize("sender", [None, "", "Alex"])
def test_explicit_sender_is_information(client: TestClient, lantern: Lantern, app: FastAPI, sender: str | None) -> None:
    connect(client, lantern)
    mail: PostServices = app.state.mail
    talk(mail)
    message = OutsideMessage(id="one", writer="one", place="home", written_at=1, sender=sender)
    lantern.incoming.append(Incoming(message, "/status"))
    eventually(lambda: lantern.seen, "read", timeout=4)
    [letter] = mail.inbox.envelopes()
    assert letter.authority == "information"


def test_full_topic_does_not_block_another(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: PostServices = app.state.mail
    mail.channel.waiting_per_topic = 1
    mail.channel.messages_per_minute = 60
    assert client.patch(BASE + "/fern", json={"mode": "topics"}).is_success
    for topic in ("a", "b"):
        talk(mail, topic)
    for index, topic in enumerate(["a", "a", "b"]):
        lantern.incoming.append(Incoming(OutsideMessage(id=str(index), topic=topic, writer="one", place="home", written_at=1), topic))
    eventually(lambda: len(lantern.seen) == 3, "read past full topic", timeout=4)
    assert lantern.answers == [None, "Wait for existing messages to be handled", None]
    assert lantern.opened == 1


def test_parallel_topics(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: PostServices = app.state.mail
    assert client.patch(BASE + "/fern", json={"mode": "topics"}).is_success
    for topic in ("slow", "fast"):
        talk(mail, topic)
    eventually(lambda: not mail.queue.pending("fern"), "created topics", timeout=5)
    mail.queue.send_test("fern", "slow", "topics")
    eventually(lambda: any(d.manifest and d.entry.topic == "slow" for d in lantern.sent), "first send started", timeout=4)
    for topic in ("slow", "fast"):
        mail.queue.send_test("fern", topic, "topics")
    eventually(lambda: any(d.manifest and d.entry.topic == "fast" for d in lantern.sent), "other topic sent", timeout=4)
    assert len([d for d in lantern.sent if d.manifest and d.entry.topic == "slow"]) == 1


@pytest.mark.parametrize("fault", ["send-refused", "wrong-result"])
def test_interrupted_delivery(client: TestClient, lantern: Lantern, app: FastAPI, fault: str) -> None:
    lantern.fault = fault
    connect(client, lantern)
    mail: PostServices = app.state.mail
    talk(mail)
    mail.queue.send_test("fern", None, "simple")
    eventually(lambda: client.get(BASE).json()[0]["unconfirmed"], "uncertain message", timeout=5)
    if fault == "wrong-result":
        assert client.get(BASE).json()[0]["failed"][0]["kind"] == "command"
    else:
        eventually(lambda: "key was refused" in client.get(BASE).text, "refusal shown", timeout=4)


@pytest.mark.parametrize("fault", ["offline", "bad-key"])
def test_a_failed_read_lets_a_running_delivery_finish(client: TestClient, lantern: Lantern, app: FastAPI, fault: str) -> None:
    lantern.fault = fault
    connect(client, lantern)
    mail: PostServices = app.state.mail
    talk(mail)
    mail.queue.send_test("fern", None, "simple")
    eventually(lambda: [entry for entry in mail.history.settled("fern") if entry.kind == "message"], "delivered", timeout=6)
    assert not client.get(BASE).json()[0]["unconfirmed"]


def test_a_waiting_message_does_not_repeat_the_warning(client: TestClient, lantern: Lantern, app: FastAPI, caplog: pytest.LogCaptureFixture) -> None:
    lantern.fault = "offline"
    lantern.results = [Result(status="retry")] * 9
    connect(client, lantern)
    mail: PostServices = app.state.mail
    talk(mail)
    mail.queue.send_test("fern", None, "simple")

    def tried_three_times() -> bool:
        lantern.now += 1  # A retry is planned only after its attempt, so the clock runs while waiting.
        return len(lantern.results) <= 6

    eventually(tried_three_times, "tried", timeout=16)
    assert sum("fern" in line and "ConnectionError" in line for line in caplog.messages) == 1


def test_read_failure_logs_once_until_recovery(client: TestClient, lantern: Lantern, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_skill_runner, "STEADY_SECONDS", 1)
    lantern.fault = "recover"
    connect(client, lantern)
    eventually(lambda: lantern.opened >= 4, "retry after a quiet connection that held", timeout=15)
    assert sum("fern" in line and "ConnectionError" in line for line in caplog.messages) == 2


def test_again_rotates_session(client: TestClient, lantern: Lantern, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(secrets, "randbelow", lambda _: 123456)
    old = confirm(client, lantern)
    new = client.post(PAIR, json={"action": "again", "session": old}).json()["session"]
    assert new != old
    page = eventually(lambda: value if (value := poll(client, new, "wait"))["code"] else {}, "new code", timeout=4)
    lantern.reply(page["code"])
    poll(client, new, "confirm")
    assert client.post(PAIR, json={"action": "confirm", "session": old}).is_error
    lantern.now += 600
    assert client.post(PAIR, json={"action": "confirm", "session": new}).is_error
    assert not lantern.safe.saved


@pytest.mark.parametrize("second_kind", ["lantern", "program"])
def test_simultaneous_connects_get_different_ids(client: TestClient, lantern: Lantern, second_kind: str) -> None:
    connect(client, lantern)
    assert client.request("DELETE", BASE + "/fern", json={"ends": []}).is_success
    pair = {"action": "start", "name": "Fern", "kind": "lantern", "values": {API_KEY: lantern.key}}
    program = {"name": "Fern", "mode": "simple", "capabilities": {"toLegion": ["text"], "modes": ["simple"]}}
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(client.post, PAIR, json=pair)
        second = workers.submit(client.post, PAIR if second_kind == "lantern" else BASE, json=pair if second_kind == "lantern" else program)
        pages = [result.result().raise_for_status().json() for result in (first, second)]
    ids = set()
    for page in pages:
        if "session" not in page:
            ids.add(page["id"])
            continue
        assert "id" not in page
        session = page["session"]
        code = eventually(lambda session=session: poll(client, session, "wait")["code"], "code", timeout=4)
        lantern.reply(code)
        assert "id" not in poll(client, session, "confirm")
        saved = client.post(PAIR, json={"action": "confirm", "session": session}).raise_for_status().json()
        ids.add(saved["id"])
    assert ids == {"fern-2", "fern-3"}
    fallback = client.post(PAIR, json={**pair, "name": "🪴"}).raise_for_status().json()["session"]
    code = eventually(lambda: poll(client, fallback, "wait")["code"], "code", timeout=4)
    lantern.reply(code)
    poll(client, fallback, "confirm")
    assert client.post(PAIR, json={"action": "confirm", "session": fallback}).raise_for_status().json()["id"] == "lantern"


def test_pairing_shortens_the_person_name(client: TestClient, lantern: Lantern) -> None:
    lantern.person = "  Alex  Smith " + "a" * 300
    session = client.post(PAIR, json={"action": "start", "name": "fern", "kind": "lantern", "values": {API_KEY: lantern.key}}).json()["session"]
    page = eventually(lambda: value if (value := poll(client, session, "wait"))["code"] else {}, "code", timeout=4)
    lantern.reply(page["code"])
    person = poll(client, session, "confirm")["person"]
    assert person.startswith("Alex Smith ")
    assert len(person) <= 126


def test_edit_and_clear_options(client: TestClient, lantern: Lantern) -> None:
    connect(client, lantern)
    folder = eventually(lambda: lantern.folder, "opened", timeout=4)
    assert folder is not None
    assert folder.name == "fern"
    lantern.safe.saving.clear()
    lantern.safe.broken = True
    for name, value, expected in [
        ("region", "quill", {"region": "quill"}),
        ("tenant", "workspace", {"region": "quill", "tenant": "workspace"}),
        ("tenant", "", {"region": "quill"}),
        ("region", "", {"region": "river"}),
    ]:
        assert edit(client, name, value).json() == ""
        assert lantern.paired_options == expected
        eventually(lambda expected=expected: lantern.opened_options == expected, "validated options in use")
        assert client.get(BASE).json()[0]["channel"]["options"] == expected
    assert lantern.folder == folder
    assert not lantern.safe.saving.is_set()


def test_options_with_a_locked_safe(client: TestClient, lantern: Lantern) -> None:
    connect(client, lantern)
    lantern.safe.locked = True
    response = edit(client, "region", "quill")
    assert response.status_code == 400
    assert "The safe is locked. Unlock it and try again." in response.text
    assert client.get(BASE).json()[0]["channel"]["options"] == {"region": "river"}


def test_refusals(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: PostServices = app.state.mail
    talk(mail)

    async def gone(_size: int) -> AsyncGenerator[bytes]:
        yield b"first"
        raise FileUnavailableError

    message = OutsideMessage(id="edited", writer="one", place="home", written_at=1)
    lantern.incoming.extend(
        [
            Refusal(id="edited", writer="other" * 60, place="home", reason="Edited"),
            Refusal(id="edited", writer="one", place="home", reason="Send it as a new message"),
            Incoming(message, "", [IncomingFile("f", "gone", gone)]),
            Incoming(message, "ok"),
        ]
    )
    eventually(lambda: len(lantern.seen) == 4, "permanent refusals", timeout=4)
    assert lantern.answers == [None, "Send it as a new message", "This file is no longer available.", None]
    assert len(mail.inbox.envelopes()) == 1
    assert dropped_messages(mail, "fern") == 1
    assert lantern.opened == 1


def test_provider_errors(client: TestClient, lantern: Lantern) -> None:
    lantern.fault = "pair-key"
    assert begin(client, lantern)["text"] == "The key was refused. Start again with a different key."
    lantern.fault = "busy"
    reason = "Another program reads this bot. [hidden]"
    assert begin(client, lantern)["text"] == reason
    lantern.fault = ""
    session = confirm(client, lantern)
    lantern.fault = "busy"
    client.post(PAIR, json={"action": "confirm", "session": session})
    eventually(lambda: reason in client.get(BASE).text, "running reason", timeout=4)


def test_metadata_budget(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    connect(client, lantern)
    mail: PostServices = app.state.mail
    talk(mail)
    message = OutsideMessage(id="big", writer="one", place="home", written_at=1)
    lantern.incoming.append(Incoming(message, "a" * (64 * 1024**2)))
    eventually(lambda: lantern.seen, "answered", timeout=8)
    assert lantern.answers[0]
    assert not mail.inbox.envelopes()


def test_failed_commit_keeps_old_key(client: TestClient, lantern: Lantern, tmp_path: Path) -> None:
    connect(client, lantern)
    old = dict(lantern.safe.saved)
    lantern.key = token_hex(16)
    database = next(tmp_path.rglob("index.sqlite3"))
    with sqlite3.connect(database) as db:
        db.execute("CREATE TRIGGER refuse BEFORE UPDATE OF data ON channels BEGIN SELECT RAISE(ABORT,'failed'); END")
    assert edit(client, API_KEY, lantern.key).is_error
    if lantern.safe.saved != old:
        pytest.fail("The old key was lost or a new one remains")
    with sqlite3.connect(database) as db:
        db.execute("DROP TRIGGER refuse")
    assert edit(client, API_KEY, lantern.key).is_success
    if len(lantern.safe.saved) != 1 or not old.keys().isdisjoint(lantern.safe.saved):
        pytest.fail("The key reference was not replaced")


def test_saving_leaves_service_and_database_free(client: TestClient, lantern: Lantern) -> None:

    session = confirm(client, lantern)
    lantern.safe.release.clear()
    with ThreadPoolExecutor(max_workers=2) as workers:
        confirmation = workers.submit(client.post, PAIR, json={"action": "confirm", "session": session})
        try:
            assert lantern.safe.saving.wait(3)
            assert workers.submit(client.get, "/status").result(timeout=2).is_success
            assert workers.submit(client.post, PAIR, json={"action": "confirm", "session": session}).result(timeout=2).is_error
            created = workers.submit(client.post, BASE, json={"name": "Other", "mode": "simple", "capabilities": {"toLegion": ["text"], "modes": ["simple"]}})
            assert created.result(timeout=2).is_success
        finally:
            lantern.safe.release.set()
        assert confirmation.result().is_success


def test_delete_stops_before_cleanup(client: TestClient, lantern: Lantern, app: FastAPI) -> None:
    lantern.fault = "slow"
    connect(client, lantern)
    mail: PostServices = app.state.mail
    talk(mail)
    mail.queue.send_test("fern", None, "simple")
    eventually(lambda: any(d.manifest for d in lantern.sent), "handed", timeout=4)
    lantern.safe.broken = True
    response = client.request("DELETE", BASE + "/fern", json={"ends": [None]})
    assert response.json()["warning"]
    assert lantern.cancelled == {"read", "send"}
    assert lantern.folder
    assert not lantern.folder.exists()


def test_orphan_removed_at_start(app: FastAPI, state: ServiceState, lantern: Lantern) -> None:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
        connect(client, lantern)
        folder = eventually(lambda: lantern.folder, "opened", timeout=4)
    assert folder is not None
    orphan = folder.parent / "orphan"
    orphan.mkdir()
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}):
        assert not orphan.exists()
        assert folder.exists()


def test_skill_and_mode_recovery(app: FastAPI, state: ServiceState, lantern: Lantern, tmp_path: Path) -> None:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
        connect(client, lantern)
        assert client.patch(BASE + "/fern", json={"name": "My lamp"}).is_success
    path = tmp_path / "skills" / "legion-lantern" / "channel.json"
    kind = json.loads(path.read_text())
    options = path.parent / "lamp/options.schema.json"
    schema = options.read_bytes()
    path.unlink()
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
        eventually(lambda: "Install the channel skill" in client.get(BASE).text, "missing", timeout=4)
        options.write_text("{broken", encoding="utf-8")
        path.write_text(json.dumps(kind))
        reason = "Legion could not read this channel's options."
        eventually(lambda: client.get("/status").json()["channels"][0]["state"] == reason, "damaged options", timeout=5)
        assert reason in client.get(BASE).text
        kind["capabilities"]["modes"] = ["topics"]
        path.write_text(json.dumps(kind))
        options.write_bytes(schema)
        eventually(lambda: "Choose a supported mode" in client.get(BASE).text, "unsupported mode", timeout=5)
        assert edit(client, API_KEY, lantern.key).is_success
        assert "My lamp" in client.get(BASE).text
        assert client.patch(BASE + "/fern", json={"mode": "topics"}).is_success
        eventually(lambda: client.get(BASE).json()[0]["state"] == "connected", "resumed", timeout=5)
        assert client.get("/status").json()["channels"][0]["state"] == "Connected"


@pytest.mark.parametrize("field", ["tenant", "region"])
def test_edit_rechecks_after_another_window_saves(client: TestClient, lantern: Lantern, monkeypatch: pytest.MonkeyPatch, field: str) -> None:
    connect(client, lantern)
    held, release = Event(), Event()
    checked: list[dict[str, str]] = []
    pair = Lamp.pair
    value = "studio" if field == "tenant" else "river"

    async def hold_first_check(lamp: Lamp, call: Callable[..., Awaitable[object]], data: dict) -> dict:
        options = data["options"]
        if options.get(field) == value:
            if not held.is_set():
                held.set()
                if not await asyncio.to_thread(release.wait, 5):
                    raise TimeoutError
            if data["secrets"][API_KEY] == lantern.key:
                checked.append(options)
        return await pair(lamp, call, data)

    monkeypatch.setattr(Lamp, "pair", hold_first_check)
    with ThreadPoolExecutor(max_workers=1) as workers:
        first = workers.submit(edit, client, field, value)
        try:
            assert held.wait(3)
            lantern.key = token_hex(16)
            assert edit(client, API_KEY, lantern.key).raise_for_status().json() == ""
            assert edit(client, "region", "quill").raise_for_status().json() == ""
            checked.clear()
        finally:
            release.set()
        assert first.result().raise_for_status().json() == ""
    expected = {"region": "quill", "tenant": "studio"} if field == "tenant" else {"region": "river"}
    assert checked == [expected]
    assert client.get(BASE).json()[0]["channel"]["options"] == expected
    eventually(lambda: lantern.opened_options == expected, "rechecked options in use")
    if lantern.opened_with != {API_KEY: lantern.key} or len(lantern.safe.saved) != 1:
        pytest.fail("The other window's key was lost or copied")


def test_concurrent_edits_wait_for_close_and_last_save_wins(client: TestClient, lantern: Lantern) -> None:
    connect(client, lantern)
    eventually(lambda: lantern.folder, "running", timeout=4)
    lantern.fault = "delayed-close"
    with ThreadPoolExecutor(max_workers=2) as workers:
        first = workers.submit(edit, client, "region", "quill")
        try:
            assert lantern.closing.wait(3)
            assert client.get(BASE).json()[0]["channel"]["options"] == {"region": "quill"}
            second = workers.submit(edit, client, "region", "river")
            eventually(lambda: client.get(BASE).json()[0]["channel"]["options"] == {"region": "river"}, "second save")
            assert client.get("/status").is_success
            assert not first.done()
            assert not second.done()
        finally:
            lantern.fault = ""
            lantern.resume.set()
        assert first.result().is_success
        assert second.result().is_success
    eventually(lambda: lantern.opened == 2, "reopened once", timeout=4)
    assert lantern.opened_options == {"region": "river"}


def test_cleanup_warning_and_retry(app: FastAPI, state: ServiceState, lantern: Lantern, monkeypatch: pytest.MonkeyPatch) -> None:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client:
        connect(client, lantern)
        folder = eventually(lambda: lantern.folder, "opened", timeout=4)
        assert folder

        def busy(path: Path) -> None:
            assert path == folder
            raise PermissionError

        with monkeypatch.context() as patch:
            patch.setattr(shutil, "rmtree", busy)
            assert client.request("DELETE", BASE + "/fern", json={"ends": []}).json()["warning"]
        assert not lantern.safe.saved
        assert folder.exists()
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}):
        assert not folder.exists()


def test_own_kind_has_its_own_action(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, channels: ChannelClient, client: TestClient) -> None:
    folder = tmp_path / "skills" / "legion-own"
    (tmp_path / "skills" / "legion-lantern").rename(folder)
    path = folder / "channel.json"
    path.write_text(path.read_text().replace('"lantern"', '"own"'))
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _: nullcontext(client))

    def act(screen: pages.Screen) -> None:
        screen.step(pages.ENTER, "Own program")
        screen.step(pages.ENTER, "Connect a channel / Lantern")
        screen.press(pages.ESC * 2)

    pages.drive(monkeypatch, tmp_path, act)
    assert not channels.channels()


@pytest.mark.parametrize(
    "case",
    [
        "outside",
        "parent",
        "link",
        "folder",
        "missing",
        "relative",
        pytest.param("device", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows device name")),
        pytest.param("stream", marks=pytest.mark.skipif(sys.platform != "win32", reason="Windows alternate stream")),
    ],
)
def test_refuses_unsafe_download_path(client: TestClient, lantern: Lantern, app: FastAPI, case: str) -> None:
    connect(client, lantern)
    folder = eventually(lambda: lantern.folder, "channel opened", timeout=5)
    assert folder is not None
    downloads = folder / "downloads"
    downloads.mkdir(exist_ok=True)
    target = downloads / "target"
    target.mkdir()
    outside = folder / "file"
    outside.write_bytes(b"a")
    (target / "file").write_bytes(b"a")
    if case == "link":
        make_link(downloads / "link", target)
    stream = target / "file:extra"
    if case == "stream":
        try:
            stream.write_bytes(b"a")
        except OSError as error:
            if getattr(error, "winerror", None) in {1, 50, 123}:
                pytest.skip("the test volume cannot make an alternate stream")
            raise
    path = {
        "outside": outside,
        "parent": downloads / ".." / "file",
        "link": downloads / "link" / "file",
        "folder": target,
        "missing": downloads / "missing",
        "relative": Path("downloads/target/file"),
        "device": downloads / "NUL",
        "stream": stream,
    }[case]
    mail: PostServices = app.state.mail
    talk(mail)
    inbox = SkillInbox(mail.channel, mail.channels.configuration("fern"), folder)
    manifest = Manifest(text="test", parts=[Part(part_id="a", display_name="file", size=1, digest=hashlib.sha256(b"a").hexdigest())])
    data = {"id": "one", "writer": "one", "place": "home", "written_at": lantern.now, "manifest": manifest.model_dump()}
    receipt = inbox.bring(data, [{"id": "a", "path": str(path)}], ())
    assert receipt.status == "dropped"
    assert receipt.answer
    assert not mail.inbox.envelopes()


def test_damaged_file_before_handover(client: TestClient, lantern: Lantern, app: FastAPI, tmp_path: Path) -> None:
    lantern.fault = "hang-open"
    connect(client, lantern)
    eventually(lantern.open_blocked.is_set, "original connection blocked in open", timeout=5)
    mail: PostServices = app.state.mail
    talk(mail)
    reader = Reader("stone", "session", "chat")
    manifest = Manifest(text="test", parts=[Part(part_id=name, display_name=name, size=1, digest=hashlib.sha256(b"a").hexdigest()) for name in ("a", "b")])
    message = Message(id="files", version=mail.topic_post.filters(reader, None).version)
    with mail.topic_post.send(reader, message, manifest) as sending:
        for name in ("a", "b"):
            sending.upload.start(name)
            sending.upload.write(b"a")
            sending.upload.end()
    file = next(tmp_path.rglob("part-1"))
    file.write_bytes(b"b")
    lantern.fault = ""
    assert edit(client, "region", "quill").is_success
    eventually(lambda: any(item.result and item.result.status == "retry" for item in mail.queue.pending("fern")), "damaged file waits", timeout=5)
    mail.queue.send_test("fern", None, "simple")
    eventually(lambda: any(d.manifest and not d.files for d in lantern.sent), "next message sent", timeout=4)
    assert not client.get(BASE).json()[0]["unconfirmed"]
    assert lantern.opened == 2  # The option edit reopened it once.
    file.write_bytes(b"a")
    lantern.now += 6
    mail.maintain()
    eventually(lambda: lantern.chunks == [b"a", b"a"], "retried after repair", timeout=6)


def test_unreachable_provider_leaves_channel_running_and_absent_key_deletes(client: TestClient, lantern: Lantern) -> None:
    connect(client, lantern)
    eventually(lambda: lantern.folder, "running", timeout=4)
    lantern.fault = "pair"
    saved = lantern.safe.saved.copy()
    lantern.key = token_hex(16)
    failed = edit(client, API_KEY, lantern.key)
    check_hidden(lantern, failed.text)
    assert "The channel could not connect. Try again." in failed.text
    assert client.get(BASE).json()[0]["state"] == "connected"
    if lantern.safe.saved != saved:
        pytest.fail("A failed provider check changed the saved key")
    lantern.safe.saved.clear()
    assert client.request("DELETE", BASE + "/fern", json={"ends": []}).status_code == 204
    assert lantern.opened == 1


@pytest.mark.parametrize(
    ("dependencies", "valid"),
    [
        ([], True),
        (["lamp-core[wire]==1.2.3"], True),
        (["lamp==1.x"], True),
        (["lamp==v1.0"], False),
        ("lamp==1", False),
        (None, False),
        ([1], False),
        (["--index-url==1"], False),
        (["lamp==1.*"], False),
        (["lamp @ https://example.invalid/wheel"], False),
        (["../lamp==1"], False),
        (["lamp==1 rubbish"], False),
        (["lamp==1\n"], False),
    ],
)
def test_discovers_program_folder(tmp_path: Path, dependencies: object, valid: bool) -> None:
    skill = tmp_path / "skills" / "legion-lantern"
    program = skill / "lamp"
    program.mkdir(parents=True)
    (skill / "SKILL.md").write_text("Lantern")
    (skill / "channel.json").write_text(
        json.dumps(
            {
                "id": "lantern",
                "name": "Lantern",
                "description": "A light",
                "program": "lamp",
                "options": "options.schema.json",
                "dependencies": dependencies,
                "capabilities": {"toLegion": ["text"], "modes": ["simple"]},
            }
        )
    )
    (program / "__main__.py").touch()
    schema = program / "options.schema.json"
    schema.write_text(json.dumps(lantern_schema()))
    kinds = SkillLibrary(tmp_path).kinds()
    assert list(kinds) == (["lantern"] if valid else [])
    if valid:
        assert kinds["lantern"].dependencies == dependencies
        assert not kinds["lantern"].schema_error
        schema.write_text(json.dumps({"type": "object", "properties": {"quota": {"type": "integer", "title": "Quota"}}}))
        assert SkillLibrary(tmp_path).kinds()["lantern"].schema_error == "Legion could not read this channel's options."
