import asyncio
import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.host._door import make_app
from legion.host._health import Health
from legion.host._post_door import PostDoor
from legion.host._service_state import ServiceState
from legion.services.post import (
    Capabilities,
    Channel,
    MailStore,
    PostError,
)
from legion.services.stores import Stores
from pydantic import SecretStr
from starlette.types import Message

_OWNER = "/post/owner/channels"
_SETTINGS = {"name": "Bridge", "mode": "topics", "capabilities": {"incoming": ["text", "files"], "outgoing": ["text", "files"], "modes": ["simple", "topics"]}}
_SETTINGS_SIMPLE = {**_SETTINGS, "mode": "simple"}


def create(owner: TestClient, config: dict[str, object], channel: str = "bridge") -> str:
    response = owner.post(_OWNER, json={**config, "id": channel})
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    key = response.json()["key"]
    if not key.startswith("ps-"):
        pytest.fail("program key has the wrong prefix")
    return key


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def metadata(identifier: str, *, topic: str | None = None, stamp: float = 1000, text: str = "fixture private text") -> dict[str, str]:
    return {"metadata": json.dumps({"id": identifier, "topic": topic, "written_at": stamp, "manifest": {"text": text}})}


@pytest.fixture
def door(tmp_path: Path) -> Iterator[tuple[TestClient, FastAPI]]:
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    with MailStore(tmp_path, session_exists=lambda _: True, clock=lambda: 1000) as store, PostDoor.open(Stores(tmp_path), lambda: store) as post:
        app = make_app(state, lambda: None, post)
        with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as owner:
            yield owner, app


def test_program_key_connects_and_rotation_revokes_it(door: tuple[TestClient, FastAPI]) -> None:
    owner, _ = door
    key = create(owner, _SETTINGS_SIMPLE)
    access = auth(key)
    assert owner.get(_OWNER).json()[0]["state"] == "waiting"
    assert owner.get("/channel").status_code == 401
    assert owner.get("/channel", headers=access).json()["id"] == "bridge"
    assert owner.get(_OWNER).json()[0]["state"] == "connected"
    assert owner.get(_OWNER, headers=access).status_code == 403
    assert key not in owner.get(_OWNER).text
    changed = owner.put(f"{_OWNER}/bridge", json={**_SETTINGS, "name": "Renamed"})
    assert changed.status_code == 204
    assert owner.get("/channel", headers=access).json()["mode"] == "topics"
    rotated = owner.post(f"{_OWNER}/bridge/key")
    assert rotated.status_code == 200
    assert owner.get(_OWNER).json()[0]["state"] == "waiting"
    assert owner.get("/channel", headers=access).status_code == 401
    new_access = auth(rotated.json()["key"])
    assert owner.get("/channel", headers=new_access).json()["id"] == "bridge"
    assert owner.delete(f"{_OWNER}/bridge").status_code == 204
    assert owner.get("/channel", headers=new_access).status_code == 401


def test_unused_key_expires_at_ten_minutes_and_only_fingerprint_is_saved(tmp_path: Path) -> None:
    now = 1000
    config = Channel(id="bridge", name="Bridge", own_program=True, mode="simple", capabilities=Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"})))
    with MailStore(tmp_path, session_exists=lambda _: True, clock=lambda: now) as store:
        first = store.keys.issue(config.id, create=config)
        saved = (tmp_path / ".legion/service/post/index.sqlite3").read_bytes()
        if first.value.encode() in saved:
            pytest.fail("raw program key was stored")
        assert sha256(first.value.encode()).hexdigest().encode() in saved
        now += 600
        with pytest.raises(PostError, match="Use the current program key"):
            store.keys.authenticate(auth(first.value)["Authorization"])
        assert store.keys.state(config.id) == "expired"
        second = store.keys.issue(config.id)
        now += 599
        store.keys.authenticate(auth(second.value)["Authorization"])
        now += 1000
        assert store.keys.authenticate(auth(second.value)["Authorization"]).channel == config.id


def test_door_refuses_before_receiving_a_body(door: tuple[TestClient, FastAPI]) -> None:
    async def exercise() -> None:
        _, app = door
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


def test_refusals_hide_private_data_and_isolate_channels(door: tuple[TestClient, FastAPI], caplog: pytest.LogCaptureFixture) -> None:
    owner, _ = door
    caplog.set_level(logging.INFO, logger="legion.post")
    key = create(owner, _SETTINGS_SIMPLE)
    peer = create(owner, _SETTINGS, "other")
    access = auth(key)
    message_id = "fixture-private-call-id"
    given_name = "fixture-private-name.txt"
    given_text = "fixture private text"
    assert owner.put(f"{_OWNER}/other/topics", json={"id": "elsewhere", "name": "Elsewhere"}).status_code == 204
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
    assert owner.get("/channel/entries/missing", headers=access).json() == responses[5].json()
    slash = owner.get("/channel/letters/", params={"data": given_text}, headers=access, follow_redirects=False)
    assert slash.status_code == 404
    assert "location" not in slash.headers
    responses.append(slash)
    no_files = {**_SETTINGS_SIMPLE, "capabilities": {"incoming": ["text"], "modes": ["simple"]}}
    assert owner.put(f"{_OWNER}/bridge", json=no_files).status_code == 204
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


def test_late_and_repeated_topic_results_and_resending_failed_commands(door: tuple[TestClient, FastAPI]) -> None:
    owner, _ = door
    access = auth(create(owner, _SETTINGS))
    topics = f"{_OWNER}/bridge/topics"
    entries = "/channel/entries"
    assert owner.put(topics, json={"id": "test", "name": "First"}).status_code == 204
    add = owner.get(entries, headers=access).json()[0]["id"]
    assert owner.put(topics, json={"id": "test", "name": "Renamed"}).status_code == 204
    renamed = owner.get(entries, headers=access).json()[0]["id"]
    assert renamed != add
    for _ in range(2):
        assert owner.post(f"{entries}/{add}/result", headers=access, json={"status": "done", "topic_id": "remote"}).status_code == 204
    updated = owner.get(f"{entries}/{renamed}", headers=access).json()
    assert updated["command"] == "topic_update"
    assert updated["name"] == "Renamed"
    assert updated["provider_topic"] == "remote"
    assert owner.post(f"{entries}/{renamed}/result", headers=access, json={"status": "failed"}).status_code == 204
    assert owner.get(_OWNER).json()[0]["failed"][0]["id"] == renamed
    assert owner.post(f"{_OWNER}/bridge/entries/{renamed}/resend").status_code == 204
    assert owner.get(entries, headers=access).json()[0]["id"] != renamed
    assert owner.put(topics, json={"id": "gone", "name": "Gone"}).status_code == 204
    removed = next(item["id"] for item in owner.get(entries, headers=access).json() if item["topic"] == "gone")
    assert owner.delete(topics, params={"id": "gone"}).status_code == 204
    for _ in range(2):
        assert owner.post(f"{entries}/{removed}/result", headers=access, json={"status": "done", "topic_id": "late-remote"}).status_code == 204
    cleanup = [item for item in owner.get(entries, headers=access).json() if item["topic"] == "gone"]
    assert len(cleanup) == 1
    assert cleanup[0]["provider_topic"] == "late-remote"


def test_rotation_aborts_an_unfinished_upload(door: tuple[TestClient, FastAPI], tmp_path: Path) -> None:
    async def exercise() -> None:
        owner, app = door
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


def test_message_limits_count_new_letters_per_channel(door: tuple[TestClient, FastAPI], monkeypatch: pytest.MonkeyPatch) -> None:
    owner, _ = door
    access = auth(create(owner, _SETTINGS_SIMPLE))
    for i in range(60):
        response = owner.post("/channel/letters", files={"metadata": (None, metadata(f"message-{i}")["metadata"])}, headers=access)
        assert response.json()["status"] == "unread"
    repeat = owner.post("/channel/letters", files={"metadata": (None, metadata("message-0")["metadata"])}, headers=access)
    assert repeat.json()["status"] == "unread"
    limited = owner.post("/channel/letters", files={"metadata": (None, metadata("message-over-limit")["metadata"])}, headers=access)
    assert limited.status_code == 429

    # Exercise the backlog check with one real letter.
    monkeypatch.setattr("legion.services.post._channel_mailbox.PROGRAM_WAITING_MESSAGES", 1)
    peer = auth(create(owner, _SETTINGS_SIMPLE, "peer"))
    assert owner.put(f"{_OWNER}/peer/topics", json={"name": "Talk", "purpose": "talk", "guardians": ["keeper"]}).status_code == 204
    first = owner.post("/channel/letters", files={"metadata": (None, metadata("another-channel")["metadata"])}, headers=peer)
    assert first.json()["status"] == "accepted"
    assert owner.post("/channel/letters", files={"metadata": (None, metadata("full-channel")["metadata"])}, headers=peer).status_code == 429


def test_rotation_ends_a_blocked_event_response(door: tuple[TestClient, FastAPI]) -> None:
    owner, app = door
    key = create(owner, _SETTINGS)
    assert owner.put(f"{_OWNER}/bridge/topics", json={"id": "talk", "name": "Talk"}).status_code == 204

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

        scope = {
            "type": "http",
            "asgi": {"spec_version": "2.4"},
            "path": "/channel/events",
            "query_string": b"",
            "method": "GET",
            "headers": [(b"host", b"127.0.0.1:9090"), (b"authorization", auth(key)["Authorization"].encode())],
        }
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:9090") as client, asyncio.timeout(5), asyncio.TaskGroup() as tasks:
            line = tasks.create_task(app(scope, receive, send))
            await blocked.wait()
            assert (await client.get("/channel", headers=auth(key))).status_code == 200
            assert (await client.post(f"{_OWNER}/bridge/key", headers=dict(owner.headers))).status_code == 200
            await line
        assert messages[-1] == {"type": "http.response.body", "body": b"", "more_body": False}

    asyncio.run(exercise())
