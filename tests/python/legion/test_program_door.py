import asyncio
import json
import logging
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event
from zipfile import ZipFile

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.host._health import Health
from legion.host._post_notices import PostNotices
from legion.host._post_summary import mail_summary
from legion.host._program_events import ProgramEvents
from legion.host._service_state import ServiceState
from legion.services.post.channels import (
    Capabilities,
    Channel,
    Topic,
    TopicStatus,
)
from legion.services.post.channels import (
    Message as PostMessage,
)
from legion.services.post.letters import (
    Manifest,
    Part,
    PostError,
    PostServices,
    Reader,
)
from legion.services.stores import Stores
from missing_safe import MissingSafe
from post_fixtures import open_test_app, open_test_post, set_test_topic
from pydantic import SecretStr
from starlette.types import Message
from waiting import eventually

_OWNER = "/post/owner/channels"
_SETTINGS = {"name": "Bridge", "mode": "topics", "capabilities": {"toLegion": ["text", "files"], "fromLegion": ["text", "files"], "modes": ["simple", "topics"]}}
_SETTINGS_SIMPLE = {**_SETTINGS, "mode": "simple"}


def create(owner: TestClient, config: dict[str, object], name: str | None = None) -> str:
    response = owner.post(_OWNER, json=config if name is None else {**config, "name": name})
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    key = response.json()["key"]
    if not key.startswith("ps-"):
        pytest.fail("program key has the wrong prefix")
    return key


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def save_topic(owner: TestClient, topic: str | None, name: str, *, channel: str = "bridge", **change: object) -> int:
    params = {} if topic is None else {"id": topic}
    return owner.patch(f"{_OWNER}/{channel}/topics", params=params, json={"name": name, **change}).status_code


def switch(owner: TestClient, group: str, value: str, *, on: bool = False, ends: tuple[str, ...] = ()) -> int:
    change = {"capability": {"group": group, "value": value, "on": on}, "ends": list(ends)}
    return owner.patch(f"{_OWNER}/bridge", json=change).status_code


_TALK = {"purpose": "talk", "guardians": {"action": "only", "value": "keeper"}}


def metadata(identifier: str, *, topic: str | None = None, stamp: float = 1000, text: str = "fixture private text") -> dict[str, str]:
    return {"metadata": json.dumps({"id": identifier, "topic": topic, "written_at": stamp, "manifest": {"text": text}})}


@pytest.fixture
def clock() -> list[float]:
    # The time of the service. A test that needs later moments sets it.
    return [1000]


@pytest.fixture
def door(tmp_path: Path, clock: list[float]) -> Iterator[tuple[TestClient, FastAPI, PostServices]]:
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    stores = Stores(tmp_path)
    events = ProgramEvents()
    with (
        open_test_post(tmp_path, session_exists=lambda _: True, clock=lambda: clock[0], entries_ready=events.signal, waiting_per_topic=1) as store,
        open_test_app(state, lambda: None, stores, store, events, safe=MissingSafe(), notices=PostNotices(stores.sessions, lambda *_: False, lambda _: True)) as app,
        TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as owner,
    ):
        yield owner, app, store


def test_program_key_connects_and_rotation_revokes_it(door: tuple[TestClient, FastAPI, PostServices], clock: list[float]) -> None:
    owner, _, _ = door
    key = create(owner, _SETTINGS_SIMPLE)
    access = auth(key)
    assert owner.get(_OWNER).json()[0]["state"] == "waiting"
    assert owner.get("/status").json()["channels"][0]["state"] == "Waiting for the program"
    refused = owner.get("/channel")
    assert refused.status_code == 401
    assert refused.json() == {"code": "unauthorized", "detail": "Use the current program key"}
    assert owner.get("/channel", headers=access).json()["id"] == "bridge"
    assert owner.get(_OWNER).json()[0]["state"] == "connected"
    health = owner.get("/status")
    assert health.json()["channels"][0]["state"] == "Connected"
    if key in health.text:
        pytest.fail("the status response includes the program key")
    assert owner.get(_OWNER, headers=access).status_code == 403
    assert key not in owner.get(_OWNER).text
    assert switch(owner, "modes", "topics", on=True) == 204
    changed = owner.patch(f"{_OWNER}/bridge", json={"mode": "topics", "name": "Renamed"})
    assert changed.status_code == 204
    assert owner.get("/channel", headers=access).json()["mode"] == "topics"
    rotated = owner.post(f"{_OWNER}/bridge/key")
    assert rotated.status_code == 200
    assert owner.get(_OWNER).json()[0]["state"] == "waiting"
    assert owner.get("/channel", headers=access).status_code == 401
    new_access = auth(rotated.json()["key"])
    assert owner.get("/channel", headers=new_access).json()["id"] == "bridge"
    other = auth(create(owner, _SETTINGS_SIMPLE, "peer"))
    assert owner.request("DELETE", f"{_OWNER}/bridge", json={"ends": []}).status_code == 204
    assert owner.get("/channel", headers=new_access).status_code == 401
    assert owner.get("/channel", headers=other).status_code == 200
    create(owner, _SETTINGS_SIMPLE, "quill")
    clock[0] += 600
    assert [channel["state"] for channel in owner.get("/status").json()["channels"]] == ["Connected", "Key expired"]


@pytest.mark.parametrize(
    ("name", "identifier", "second"),
    [
        ("  MY_Bot  42  ", "my-bot-42", "my-bot-42-2"),
        ("Мій бот", "program", "program-2"),
        ("🪴", "program", "program-2"),
        ("-" * 8, "program", "program-2"),
        ("A" * 140, "a" * 128, "a" * 126 + "-2"),
    ],
)
def test_program_name_makes_an_id_and_removed_ids_stay_taken(door: tuple[TestClient, FastAPI, PostServices], name: str, identifier: str, second: str) -> None:
    owner, _, store = door
    settings = {**_SETTINGS_SIMPLE, "name": name}
    assert owner.post(_OWNER, json={**settings, "id": "manual"}).status_code == 400
    assert owner.post(_OWNER, json={**settings, "name": "  "}).status_code == 400
    assert owner.post(_OWNER, json=settings).raise_for_status().json()["id"] == identifier
    assert store.channels.configuration(identifier).name == name
    assert owner.request("DELETE", f"{_OWNER}/{identifier}", json={"ends": []}).status_code == 204
    assert owner.post(_OWNER, json=settings).raise_for_status().json()["id"] == second
    assert owner.post(_OWNER, json=settings).raise_for_status().json()["id"] == second.removesuffix("-2") + "-3"


def test_service_status_answers_while_channel_read_is_blocked(door: tuple[TestClient, FastAPI, PostServices], monkeypatch: pytest.MonkeyPatch) -> None:
    owner, _, store = door
    reading = Event()
    release = Event()
    channel_list = store.channels.channel_list

    def blocked() -> list[Channel]:
        reading.set()
        eventually(release.is_set, "permission to read channels", timeout=10)
        return channel_list()

    monkeypatch.setattr(store.channels, "channel_list", blocked)
    with ThreadPoolExecutor(max_workers=1) as caller:
        response = caller.submit(owner.get, "/status")
        try:
            eventually(reading.is_set, "service starts reading channels")
            health = response.result(timeout=1)
            assert health.status_code == 200
            assert health.json()["pid"] == 42
            assert health.json()["post_available"] is True
            assert health.json()["channels"] is None
        finally:
            release.set()


def test_unused_key_expires_at_ten_minutes_and_only_fingerprint_is_saved(tmp_path: Path) -> None:
    now = 1000.1234567890123
    config = Channel(id="bridge", name="Bridge", own_program=True, mode="simple", capabilities=Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"})))
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=lambda: now) as store:
        first = store.keys.create(config.name, config.mode, config.capabilities)
        index = tmp_path / ".legion/service/post/index.sqlite3"
        saved = index.read_bytes()
        if first.value.encode() in saved:
            pytest.fail("raw program key was stored")
        digest = sha256(first.value.encode()).hexdigest()
        with closing(sqlite3.connect(index)) as db:
            stored = db.execute("SELECT program_key_hash FROM channels WHERE id = ?", [config.id]).fetchone()[0]
            matches = [line for line in db.iterdump() if digest in line]
        if stored != digest or len(matches) != 1 or saved.count(digest.encode()) != 1:
            pytest.fail("program key fingerprint was not stored in exactly one place")
        assert store.keys.status(config.id).issued == first.issued == now
        assert store.channels.configuration(config.id) == config
        now += 600
        with pytest.raises(PostError, match="Use the current program key"):
            store.keys.authenticate(auth(first.value)["Authorization"])
        assert store.keys.status(config.id).state == "expired"
        second = store.keys.issue(config.id)
        now += 599
        store.keys.authenticate(auth(second.value)["Authorization"])
        now += 1000
        assert store.keys.authenticate(auth(second.value)["Authorization"]).channel == config.id


def test_door_refuses_before_receiving_a_body(door: tuple[TestClient, FastAPI, PostServices]) -> None:
    async def exercise() -> None:
        _, app, _ = door
        messages: list[Message] = []

        async def read() -> Message:
            pytest.fail("request body was read before authentication")

        async def send(message: Message) -> None:
            messages.append(message)

        await app(
            {"type": "http", "path": "/channel/letters", "method": "POST", "headers": [(b"host", b"127.0.0.1:9090"), (b"authorization", b"Bearer ps-wrong")]},
            read,
            send,
        )
        assert messages[0]["status"] == 401

    asyncio.run(exercise())


def test_refusals_hide_private_data_and_isolate_channels(door: tuple[TestClient, FastAPI, PostServices], caplog: pytest.LogCaptureFixture) -> None:
    owner, _, _ = door
    caplog.set_level(logging.INFO, logger="legion.post")
    key = create(owner, _SETTINGS_SIMPLE)
    peer = create(owner, _SETTINGS, "other")
    access = auth(key)
    message_id = "fixture-private-call-id"
    given_name = "fixture-private-name.txt"
    given_text = "fixture private text"
    assert save_topic(owner, "elsewhere", "Elsewhere", channel="other") == 204
    peer_entry = owner.get("/channel/entries", headers=auth(peer)).json()[0]["id"]
    path = f"/channel/entries/{peer_entry}"
    responses = [
        owner.post("/stop", headers=access),
        owner.get("/channel", headers={**access, "Host": "elsewhere"}),
        owner.get("/channel", headers={**access, "Origin": "https://example.test"}),
        owner.get("/channel", headers=[*access.items(), *access.items()]),
        owner.get("/channel", headers=auth("ps-invalid")),
        owner.get(path, headers=access),
        owner.get(f"{path}/files", params={"file": given_name}, headers=access),
        owner.get(f"{path}/files/{peer_entry}", headers=access),
        owner.post(f"{path}/result", json={"status": "done"}, headers=access),
        owner.post("/channel/letters", data=metadata(message_id, topic="elsewhere"), files={"data": (given_name, b"private")}, headers=access),
        owner.post("/channel/letters", data=metadata(message_id, stamp=1061), files={"data": (given_name, b"private")}, headers=access),
        owner.post("/channel/letters", data={"metadata": "{bad json " + given_text}, files={"data": (given_name, b"private")}, headers=access),
        owner.post("/channel/entries/missing/result", json={"status": given_text}, headers=access),
    ]
    assert [response.status_code for response in responses] == [403, 403, 403, 401, 401, 403, 403, 403, 403, 403, 400, 400, 400]
    unknown = "/channel/entries/missing"
    unknown_responses = [
        owner.get(unknown, headers=access),
        owner.get(f"{unknown}/files", params={"file": given_name}, headers=access),
        owner.get(f"{unknown}/files/{peer_entry}", headers=access),
        owner.post(f"{unknown}/result", json={"status": "done"}, headers=access),
    ]
    assert [(response.status_code, response.json()) for response in unknown_responses] == [(response.status_code, response.json()) for response in responses[5:9]]
    responses.extend(unknown_responses)
    slash = owner.get("/channel/letters/", params={"data": given_text}, headers=access, follow_redirects=False)
    assert slash.status_code == 404
    assert "location" not in slash.headers
    responses.append(slash)
    assert switch(owner, "incoming", "files") == 204
    for value in ("text", "files"):
        assert switch(owner, "outgoing", value) == 204
    upload = json.loads(metadata(message_id)["metadata"])
    part = {"part_id": "part", "display_name": given_name, "digest": sha256(b"private").hexdigest(), "size": 7}
    upload["manifest"]["parts"] = [part]
    refused = owner.post("/channel/letters", files={"metadata": (None, json.dumps(upload)), "part": (given_name, b"private")}, headers=access)
    assert refused.status_code == 403
    responses.append(refused)
    part["part_id"] = "../" + given_name
    invalid = owner.post("/channel/letters", files={"metadata": (None, json.dumps(upload)), "part": (given_name, b"private")}, headers=access)
    assert invalid.status_code == 400
    responses.append(invalid)
    visible = caplog.text + "".join(response.text + str(response.headers) for response in responses)
    for value in (key, peer, message_id, given_name, given_text, peer_entry):
        if value in visible:
            pytest.fail("a refusal exposed private data")


def test_late_and_repeated_topic_results_and_resending_failed_commands(door: tuple[TestClient, FastAPI, PostServices]) -> None:
    owner, _, _ = door
    access = auth(create(owner, _SETTINGS))
    topics = f"{_OWNER}/bridge/topics"
    entries = "/channel/entries"
    assert save_topic(owner, "test", "First") == 204
    add = owner.get(entries, headers=access).json()[0]["id"]
    assert save_topic(owner, "test", "Renamed") == 204
    renamed = owner.get(entries, headers=access).json()[0]["id"]
    assert renamed != add
    for _ in range(2):
        assert owner.post(f"{entries}/{add}/result", headers=access, json={"status": "done", "topic_id": "remote"}).status_code == 204
    updated = owner.get(f"{entries}/{renamed}", headers=access).json()
    assert owner.get(entries, headers=access).json() == [updated]
    owner_command = owner.get(_OWNER).json()[0]["commands"][0]
    assert owner_command["command"]["kind"] == "topic_update"
    assert owner_command["provider_topic"] == "remote"
    assert updated["command"] == "topic_update"
    assert updated["name"] == "Renamed"
    assert updated["provider_topic"] == "remote"
    assert owner.post(f"{entries}/{renamed}/result", headers=access, json={"status": "failed"}).status_code == 204
    failed = owner.get(_OWNER).json()[0]["failed"][0]
    assert failed["id"] == renamed
    assert failed["command"]["kind"] == "topic_update"
    assert failed["provider_topic"] == "remote"
    assert owner.post(f"{_OWNER}/bridge/entries/{renamed}/resend").status_code == 204
    resent = owner.get(entries, headers=access).json()[0]
    assert resent["id"] != renamed
    assert resent["command"] == "topic_update"
    assert resent["provider_topic"] == "remote"
    assert owner.post(f"{entries}/{resent['id']}/result", headers=access, json={"status": "done", "reason": "unavailable"}).status_code == 204
    assert owner.post(f"{_OWNER}/bridge/entries/{resent['id']}/resend").status_code == 409
    assert owner.get(entries, headers=access).json() == []
    assert save_topic(owner, "swapped", "Before") == 204
    first = next(item["id"] for item in owner.get(entries, headers=access).json() if item["topic"] == "swapped")
    assert save_topic(owner, "swapped", "After") == 204
    second = next(item["id"] for item in owner.get(entries, headers=access).json() if item["topic"] == "swapped")
    assert owner.post(f"{entries}/{second}/result", headers=access, json={"status": "failed"}).status_code == 204
    assert owner.post(f"{entries}/{first}/result", headers=access, json={"status": "done", "topic_id": "swapped-remote"}).status_code == 204
    assert owner.post(f"{_OWNER}/bridge/entries/{second}/resend").status_code == 204
    repeated = next(item for item in owner.get(entries, headers=access).json() if item["topic"] == "swapped")
    assert (repeated["command"], repeated["name"], repeated["provider_topic"]) == ("topic_update", "After", "swapped-remote")
    assert save_topic(owner, "gone", "Gone") == 204
    removed = next(item["id"] for item in owner.get(entries, headers=access).json() if item["topic"] == "gone")
    assert owner.delete(topics, params={"id": "gone"}).status_code == 204
    for _ in range(2):
        assert owner.post(f"{entries}/{removed}/result", headers=access, json={"status": "done", "topic_id": "late-remote"}).status_code == 204
    cleanup = [item for item in owner.get(entries, headers=access).json() if item["topic"] == "gone"]
    assert len(cleanup) == 1
    assert cleanup[0]["provider_topic"] == "late-remote"


def test_rotation_aborts_an_unfinished_upload(door: tuple[TestClient, FastAPI, PostServices], tmp_path: Path) -> None:
    async def exercise() -> None:
        owner, app, _ = door
        key = create(owner, _SETTINGS_SIMPLE)
        started = asyncio.Event()

        async def body():
            yield b'--post\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n'
            form = json.loads(metadata("unfinished")["metadata"])
            form["manifest"]["parts"] = [{"part_id": "file", "display_name": "fixture.bin", "size": 4, "digest": sha256(b"data").hexdigest()}]
            yield json.dumps(form).encode()
            yield b'\r\n--post\r\nContent-Disposition: form-data; name="file"; filename="fixture.bin"\r\n\r\n'
            started.set()
            await asyncio.Future()

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:9090") as program:
            # Both HTTP calls need the same loop for the ASGI cancellation to match the real host.
            owner_auth = dict(owner.headers)
            upload = asyncio.create_task(program.post("/channel/letters", headers={**auth(key), "Content-Type": "multipart/form-data; boundary=post"}, content=body()))
            async with asyncio.timeout(5):
                await started.wait()
                rotated = await program.post(f"{_OWNER}/bridge/key", headers=owner_auth)
                assert rotated.status_code == 200
                assert (await upload).status_code == 401
        assert not list((tmp_path / ".legion/service/post").glob("stage-*"))

    asyncio.run(exercise())


@pytest.mark.parametrize(
    ("change", "status", "receipt"),
    [
        ("destination", 200, "changed"),
        ("topic", 200, "unread"),
        ("capability", 403, None),
    ],
)
def test_upload_rechecks_topic_and_capabilities(door: tuple[TestClient, FastAPI, PostServices], change: str, status: int, receipt: str | None) -> None:
    owner, app, store = door
    key = create(owner, _SETTINGS)
    route = f"{_OWNER}/bridge/topics"
    assert save_topic(owner, "talk", "Talk", **_TALK) == 204

    async def exercise() -> None:
        started = asyncio.Event()
        resume = asyncio.Event()

        async def body():
            form = json.loads(metadata("fixture-message", topic="talk")["metadata"])
            form["manifest"]["parts"] = [{"part_id": "file", "display_name": "fixture.bin", "size": 4, "digest": sha256(b"data").hexdigest()}]
            yield b'--post\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n' + json.dumps(form).encode()
            yield b'\r\n--post\r\nContent-Disposition: form-data; name="file"; filename="fixture.bin"\r\n\r\nda'
            started.set()
            await resume.wait()
            yield b"ta\r\n--post--\r\n"

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:9090") as client, asyncio.timeout(5):
            headers = {**auth(key), "Content-Type": "multipart/form-data; boundary=post"}
            async with asyncio.TaskGroup() as tasks:
                upload = tasks.create_task(client.post("/channel/letters", headers=headers, content=body()))
                await started.wait()
                if change == "destination":
                    edited = await client.patch(route, params={"id": "talk"}, json={"guardians": {"action": "only", "value": "other"}}, headers=dict(owner.headers))
                elif change == "topic":
                    edited = await client.delete(route, params={"id": "talk"}, headers=dict(owner.headers))
                else:
                    change_files = {"capability": {"group": "incoming", "value": "files", "on": False}}
                    edited = await client.patch(f"{_OWNER}/bridge", json=change_files, headers=dict(owner.headers))
                assert edited.status_code == 204
                resume.set()
                response = await upload
            assert response.status_code == status
            if receipt is not None:
                assert response.json()["status"] == receipt
                assert response.json()["letter_id"] is None

    asyncio.run(exercise())
    for guardian in ("keeper", "other"):
        assert store.letters.waiting(Reader(guardian, "session", "conversation")) == []


def test_message_limits_count_new_letters_per_channel(door: tuple[TestClient, FastAPI, PostServices]) -> None:
    owner, _, _ = door
    access = auth(create(owner, _SETTINGS_SIMPLE))
    for i in range(60):
        response = owner.post("/channel/letters", files={"metadata": (None, metadata(f"message-{i}")["metadata"])}, headers=access)
        assert response.json()["status"] == "unread"
    repeat = owner.post("/channel/letters", files={"metadata": (None, metadata("message-0")["metadata"])}, headers=access)
    assert repeat.json()["status"] == "unread"
    limited = owner.post("/channel/letters", files={"metadata": (None, metadata("message-over-limit")["metadata"])}, headers=access)
    assert limited.status_code == 429
    assert limited.json() == {"code": "rate", "detail": "Wait before sending more messages"}
    peer = auth(create(owner, _SETTINGS_SIMPLE, "peer"))
    assert owner.post("/channel/letters", files={"metadata": (None, metadata("first")["metadata"])}, headers=peer).json()["status"] == "unread"


def test_waiting_letters_count_per_topic_until_finished(door: tuple[TestClient, FastAPI, PostServices]) -> None:
    owner, _, store = door
    access = auth(create(owner, _SETTINGS))
    for topic in ("first", "second"):
        assert save_topic(owner, topic, topic, **_TALK) == 204

    def bring(identifier: str, topic: str) -> httpx.Response:
        return owner.post("/channel/letters", files={"metadata": (None, metadata(identifier, topic=topic)["metadata"])}, headers=access)

    first = bring("message-1", "first").json()
    assert first["status"] == "accepted"
    refused = bring("message-2", "first")
    assert refused.status_code == 429
    assert refused.json() == {"code": "backlog", "detail": "Wait for existing messages to be handled"}
    assert bring("message-3", "second").json()["status"] == "accepted"
    reader = Reader("keeper", "session", "conversation")
    store.letters.take(reader, first["letter_id"])
    assert bring("message-2", "first").status_code == 429
    store.letters.finish(reader, first["letter_id"])
    assert bring("message-2", "first").json()["status"] == "accepted"
    assert save_topic(owner, None, "General", **_TALK) == 204
    assert bring("message-4", "").json()["status"] == "accepted"
    assert bring("message-5", "").status_code == 429


@pytest.mark.parametrize("download", ["events", "file", "zip"])
def test_rotation_ends_blocked_responses(
    door: tuple[TestClient, FastAPI, PostServices],
    queued_files: tuple[str, str],
    download: str,
) -> None:
    owner, app, _ = door
    entry, key = queued_files
    path = {"events": "/channel/events", "file": f"{entry}/files/file", "zip": f"{entry}/files"}[download]

    async def exercise() -> None:
        blocked = asyncio.Event()
        messages: list[Message] = []

        async def receive() -> Message:
            await asyncio.Future()
            raise AssertionError("Unexpected request body")

        async def send(message: Message) -> None:
            messages.append(message)
            if message["type"] == "http.response.body" and message.get("more_body"):
                blocked.set()
                await asyncio.Future()

        async def transfer() -> None:
            scope = {
                "type": "http",
                "asgi": {"spec_version": "2.4"},
                "path": path,
                "query_string": b"",
                "method": "GET",
                "headers": [(b"host", b"127.0.0.1:9090"), (b"authorization", auth(key)["Authorization"].encode())],
            }
            if download == "events":
                await app(scope, receive, send)
            else:
                with pytest.raises(asyncio.CancelledError):
                    await app(scope, receive, send)

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:9090") as client, asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            line = tasks.create_task(transfer())
            await blocked.wait()
            assert (await client.get("/channel", headers=auth(key))).status_code == 200
            rotated = await client.post(f"{_OWNER}/bridge/key", headers=dict(owner.headers))
            assert rotated.status_code == 200
            await line
            assert (await client.get(f"{entry}/files/file", headers=auth(rotated.json()["key"]))).content == b"first"
        assert messages[0]["status"] == 200
        assert messages[-1].get("more_body") is (download != "events")

    asyncio.run(exercise())


def test_channel_wire_settings_and_mode_round_trip(door: tuple[TestClient, FastAPI, PostServices]) -> None:
    owner, _, _ = door
    settings = {"name": "bridge", "mode": "topics", "capabilities": {"toLegion": ["text"], "fromLegion": ["text"], "modes": ["simple", "topics"]}}
    access = auth(create(owner, settings))
    channel = f"{_OWNER}/bridge"
    obsolete = {"incoming": ["text"], "outgoing": ["text"], "modes": ["topics"]}
    assert owner.patch(channel, json={"capabilities": obsolete}).status_code == 400
    for config in (owner.get(_OWNER).json()[0]["channel"], owner.get("/channel", headers=access).json()):
        assert set(config["capabilities"]) == {"toLegion", "fromLegion", "modes"}
        assert config["capabilities"]["toLegion"] == ["text"]
        assert config["capabilities"]["fromLegion"] == ["text"]
    assert owner.get(_OWNER).json()[0]["channel"]["name"] == "bridge"
    assert save_topic(owner, "old", "Old") == 204
    [topic] = owner.get(_OWNER).json()[0]["topics"]
    assert (topic["id"], topic["stopped"], topic["reason"], topic["command_waiting"]) == ("old", True, "Nobody reads this topic", True)
    [old] = owner.get("/channel/entries", headers=access).json()
    # Without the topics capability the mode follows. The channel sees no named topics until it returns.
    assert switch(owner, "modes", "topics") == 204
    assert owner.get("/channel", headers=access).json()["topics"] == []
    assert owner.get("/channel/entries", headers=access).json() == []
    assert owner.get(_OWNER).json()[0]["topics"][0]["reason"] == "This topic rests in simple mode"
    assert owner.get(_OWNER).json()[0]["channel"]["capabilities"]["modes"] == ["simple"]
    assert switch(owner, "modes", "topics", on=True) == 204
    assert owner.patch(channel, json={"mode": "topics"}).status_code == 204
    assert owner.get("/channel", headers=access).json()["topics"] == [{"id": "old", "name": "Old"}]
    mode, restored = owner.get("/channel/entries", headers=access).json()
    assert (mode["command"], mode["mode"]) == ("mode_update", "topics")
    assert (restored["command"], restored["topic"]) == ("topic_add", "old")
    assert owner.get(f"/channel/entries/{old['id']}", headers=access).status_code == 403
    assert owner.post(f"{channel}/entries/{old['id']}/resend").status_code == 409
    for topic_id in ("old", "unknown"):
        response = owner.post("/channel/letters", files={"metadata": (None, metadata(topic_id, topic=topic_id)["metadata"])}, headers=access)
        assert response.json() == {"status": "unread", "letter_id": None, "answer": "Nobody reads this topic."}


def test_guardian_header_is_refused_on_owner_calls(door: tuple[TestClient, FastAPI, PostServices], caplog: pytest.LogCaptureFixture) -> None:
    owner, _, _ = door
    create(owner, _SETTINGS_SIMPLE)
    channel = f"{_OWNER}/bridge"
    call_id = "fixture-private-call-id"
    headers = {"Legion-Call-Id": call_id}
    responses = [
        owner.post("/post/owner/inbox", headers=headers),
        owner.get(_OWNER, headers=headers),
        owner.post(_OWNER, headers=headers),
        owner.patch(channel, headers=headers),
        owner.delete(channel, headers=headers),
        owner.post(f"{channel}/key", headers=headers),
        owner.patch(f"{channel}/topics", headers=headers),
        owner.delete(f"{channel}/topics", headers=headers),
        owner.post(f"{channel}/entries/missing/resend", headers=headers),
    ]
    assert all(response.status_code == 403 and response.json() == responses[0].json() for response in responses)
    assert call_id not in caplog.text + "".join(response.text + str(response.headers) for response in responses)


@pytest.mark.parametrize(
    ("sender", "forwarded", "preview", "authority"),
    [
        ("left out", False, "Bridge", "owner_word"),
        ("left out", True, "Bridge", "information"),
        (None, False, "Bridge", "information"),
        ("", False, "Bridge", "information"),
        (" \u00a0\t", False, "Bridge", "information"),
        ("A" * 1000, False, "A" * 120, "information"),
        ("Reader\x1b[2J\u202e\nsecond line", True, "Reader [2J", "information"),
    ],
)
def test_a_named_sender_is_cleaned_and_never_the_owner(
    door: tuple[TestClient, FastAPI, PostServices],
    tmp_path: Path,
    sender: str | None,
    forwarded: bool,
    preview: str,
    authority: str,
) -> None:
    owner, _, store = door
    access = auth(create(owner, _SETTINGS_SIMPLE))
    assert save_topic(owner, None, "Talk", **_TALK) == 204
    form = json.loads(metadata("message")["metadata"])
    form["forwarded"] = forwarded
    if sender != "left out":
        form["sender"] = sender
    receipt = owner.post("/channel/letters", files={"metadata": (None, json.dumps(form))}, headers=access).json()
    reader = Reader("keeper", "session", "conversation")
    letter = store.letters.fetch(reader, receipt["letter_id"]).envelope
    assert (letter.source_name, letter.authority) == (preview, authority)
    assert f"channel bridge · {preview} · fixture private text" in mail_summary(store.letters, store.channels, Stores(tmp_path).sessions, reader, None)


@pytest.mark.parametrize("field", ["writer", "place", "authority", "owner_word", "channel"])
def test_program_cannot_supply_post_owned_fields(door: tuple[TestClient, FastAPI, PostServices], field: str, caplog: pytest.LogCaptureFixture) -> None:
    owner, _, _ = door
    access = auth(create(owner, _SETTINGS_SIMPLE))
    text = "fixture private metadata"
    form = json.loads(metadata("message", text=text)["metadata"])
    form[field] = text
    response = owner.post("/channel/letters", files={"metadata": (None, json.dumps(form))}, headers=access)
    assert response.status_code == 400
    assert text not in response.text + str(response.headers) + caplog.text


def test_concurrent_rotations_leave_one_key_and_old_key_cannot_report_results(door: tuple[TestClient, FastAPI, PostServices]) -> None:
    owner, app, _ = door
    old = auth(create(owner, _SETTINGS))
    assert save_topic(owner, "talk", "Talk") == 204
    [command] = owner.get("/channel/entries", headers=old).json()
    result = f"/channel/entries/{command['id']}/result"

    async def exercise() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:9090") as client:
            rotated = await asyncio.gather(*(client.post(f"{_OWNER}/bridge/key", headers=dict(owner.headers)) for _ in range(8)))
            assert [response.status_code for response in rotated] == [200] * 8
            keys = [auth(response.json()["key"]) for response in rotated]
            states = [await client.get("/channel", headers=headers) for headers in keys]
            assert sorted(response.status_code for response in states) == [200, *([401] * 7)]
            [active] = [key for key, response in zip(keys, states, strict=True) if response.status_code == 200]
            assert (await client.post(result, json={"status": "done"}, headers=old)).status_code == 401
            assert (await client.get("/channel/entries", headers=active)).json() == [command]

    asyncio.run(exercise())


@pytest.fixture
def queued_files(door: tuple[TestClient, FastAPI, PostServices]) -> tuple[str, str]:
    owner, _, store = door
    key = create(owner, _SETTINGS_SIMPLE)
    set_test_topic(store, "bridge", Topic(name="Updates", purpose="follow", what_to_send="Updates"))
    reader = Reader("keeper", "session", "conversation")
    filters = store.topic_post.filters(reader, None)
    files = {"file": ("one-note.txt", b"first"), "file-one": ("note.txt", b"second"), "FILE": ("one-NOTE.TXT", b"third")}
    manifest = Manifest(text="Updates", parts=[Part(part_id=part_id, display_name=name, size=len(data), digest=sha256(data).hexdigest()) for part_id, (name, data) in files.items()])
    message = PostMessage(id="updates", version=filters.version, text_ids=frozenset({filters.texts[0].id}))
    with store.topic_post.send(reader, message, manifest) as sent:
        for part_id, (_, data) in files.items():
            sent.upload.start(part_id)
            sent.upload.write(data)
            sent.upload.end()
    [entry] = owner.get("/channel/entries", headers=auth(key)).json()
    return f"/channel/entries/{entry['id']}", key


def test_zip_names_are_unique_and_files_stay_readable_during_retry(
    door: tuple[TestClient, FastAPI, PostServices],
    queued_files: tuple[str, str],
    recwarn: pytest.WarningsRecorder,
) -> None:
    owner, _, _ = door
    entry, key = queued_files
    access = auth(key)
    assert owner.post(f"{entry}/result", json={"status": "retry", "retry_at": 1030}, headers=access).status_code == 204
    assert owner.get("/channel/entries", headers=access).json() == []
    assert owner.get(entry, headers=access).json()["text"] == "Updates"
    assert owner.get(f"{entry}/files/file", headers={**access, "Range": "bytes=1-"}).content == b"irst"
    response = owner.get(f"{entry}/files", headers=access)
    assert response.status_code == 200
    with ZipFile(BytesIO(response.content)) as archive:
        names = archive.namelist()
        assert len({name.casefold() for name in names}) == 3
        assert names == ["FILE~1-one-NOTE.TXT", "file~2-one-note.txt", "file-one~3-note.txt"]
        assert [archive.read(name) for name in names] == [b"third", b"first", b"second"]
    assert not recwarn
    assert owner.post(f"{entry}/result", json={"status": "arrived"}, headers=access).status_code == 204
    for path in (entry, f"{entry}/files/file", f"{entry}/files"):
        assert owner.get(path, headers=access).status_code == 403


def test_parallel_incoming_repeats_and_rate_limit(door: tuple[TestClient, FastAPI, PostServices]) -> None:
    owner, app, _ = door
    access = auth(create(owner, _SETTINGS_SIMPLE))

    async def exercise() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:9090") as client, asyncio.timeout(15):

            async def bring(identifier: str, text: str) -> int:
                form = metadata(identifier, text=text)["metadata"]
                response = await client.post("/channel/letters", files={"metadata": (None, form)}, headers=access)
                if response.status_code >= 400 and text in response.text + str(response.headers):
                    pytest.fail("a refusal exposed private text")
                return response.status_code

            repeated = await asyncio.gather(*(bring("repeated", f"fixture text {i}") for i in range(8)))
            assert sorted(repeated) == [200, *([409] * 7)]
            new = await asyncio.gather(*(bring(f"new-{i}", "fixture new text") for i in range(60)))
            assert sorted(new) == [*([200] * 59), 429]

    asyncio.run(exercise())


@pytest.mark.parametrize(
    "body",
    [
        '{"id":"message","written_at":NaN,"manifest":{"text":"fixture text"}}',
        '{"id":"message","written_at":1e999,"manifest":{"text":"fixture text"}}',
        '{"id":"message","written_at":1000,"manifest":{"text":"\\ud800"}}',
        '{"id":"message","written_at":' + "9" * 5000 + ',"manifest":{"text":"fixture text"}}',
        '{"id":"message","written_at":1000,"manifest":{"text":' + "[" * 2000,
    ],
)
def test_invalid_metadata_is_refused_without_input(door: tuple[TestClient, FastAPI, PostServices], body: str) -> None:
    owner, _, _ = door
    access = auth(create(owner, _SETTINGS_SIMPLE))
    response = owner.post("/channel/letters", files={"metadata": (None, body)}, headers=access)
    assert response.status_code == 400
    assert response.json() == {"code": "invalid", "detail": "Invalid Post metadata"}


@pytest.mark.parametrize("moment", ["before", "after"])
def test_a_yes_to_facts_from_two_moments_switches_no_orders_on(door: tuple[TestClient, FastAPI, PostServices], monkeypatch: pytest.MonkeyPatch, moment: str) -> None:
    owner, _, store = door
    create(owner, _SETTINGS)
    assert store.channels.configuration("bridge").mode == "topics"
    set_test_topic(store, "bridge", Topic(name="bridge", purpose="talk", guardians=frozenset({"river"})))
    read = store.topics.topic_statuses

    def changed_meanwhile(channel: str) -> list[TopicStatus]:
        # Another window changes the mode directly before or after the topics are read.
        early = read(channel)
        assert owner.patch(f"{_OWNER}/bridge", json={"mode": "simple", "ends": ["talk"]}).status_code in (204, 409)
        return early if moment == "after" else read(channel)

    monkeypatch.setattr(store.topics, "topic_statuses", changed_meanwhile)
    [shown] = owner.get(_OWNER).json()
    [topic] = [item for item in shown["topics"] if item["id"] is None]

    answer = owner.put(f"{_OWNER}/bridge/orders", json={"revision": topic["revision"]})

    assert answer.status_code == (409 if moment == "after" else 204)
    assert shown["channel"]["mode"] == "simple"
