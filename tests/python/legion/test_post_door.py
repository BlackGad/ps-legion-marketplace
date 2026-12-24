import asyncio
import hashlib
import json
import tracemalloc
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.core._launch_record import GuardianLaunch, launch_path
from legion.core._place import find_place
from legion.host._door import make_app
from legion.host._health import Health
from legion.host._post_door import PostDoor
from legion.host._service_state import ServiceState
from legion.services.post import MailStore
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores
from post_fixtures import (
    CALL_HEADER,
    LETTERS,
    PARTS,
    caller,
    mailbox,
    pack,
)
from pydantic import SecretStr
from starlette.types import Message, Receive


@pytest.fixture
def state() -> ServiceState:
    return ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))


@pytest.fixture
def app(tmp_path: Path, state: ServiceState, monkeypatch: pytest.MonkeyPatch) -> Iterator[FastAPI]:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    stores = Stores(tmp_path)
    with PostDoor.open(stores, lambda: MailStore(tmp_path, session_exists=stores.sessions.session_exists)) as post:
        yield make_app(state, lambda: None, post)


@pytest.fixture
def client(app: FastAPI, state: ServiceState) -> Iterator[TestClient]:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as door:
        yield door


def proof(launch: GuardianLaunch) -> dict[str, str]:
    return {CALL_HEADER: launch.call_id}


def test_open_chat_takes_guardian_mail_with_a_repository_label(tmp_path: Path, client: TestClient) -> None:
    source = mailbox(tmp_path, "source", "sender")
    target = mailbox(tmp_path, "target")
    sender = proof(caller(tmp_path, source, guardian="sender"))
    recipient = caller(tmp_path, source, open_chat=True)
    headers = proof(recipient)
    sent = client.post(LETTERS, data=pack(target), files=PARTS, headers=sender)
    assert sent.status_code == 200, sent.json()
    letter = f"{LETTERS}/{sent.json()['letter_id']}"
    assert client.get(letter, headers=sender).status_code == 404
    assert client.get(f"{letter}/files/note", headers=sender).status_code == 404
    assert client.post(f"{letter}/take", headers=sender).status_code == 404
    assert client.get(letter, headers=headers).json()["envelope"]["state"] == "new"
    assert client.post(f"{letter}/done", headers=headers).status_code == 409
    taken = client.post(f"{letter}/take", headers=headers)
    assert taken.status_code == 200
    assert taken.json()["envelope"]["taken_session"] == recipient.session_id
    assert taken.json()["envelope"]["taken_conversation"] == recipient.conversation_id
    assert client.post(f"{letter}/take", headers=headers).json() == taken.json()
    file = f"{letter}/files/note"
    assert client.get(file, headers=headers).content == PARTS["note"]
    for value, expected in (("bytes=1-1", b"\xff"), ("bytes=1-", b"\xff\n"), ("bytes=-1", b"\n")):
        response = client.get(file, headers={**headers, "Range": value})
        assert response.status_code == 206
        assert response.content == expected
    invalid = client.get(file, headers={**headers, "Range": "bytes=3-"})
    assert invalid.status_code == 416
    assert invalid.headers["Content-Range"] == "bytes */3"
    assert client.get(f"{letter}/files/missing", headers=headers).status_code == 404
    done = client.post(f"{letter}/done", json={"note": "Complete"}, headers=headers)
    assert done.json()["note"] == "Complete"
    assert done.json()["state"] == "done"
    assert client.get(LETTERS, headers=headers).json() == []


def test_repository_mail_requires_a_completed_read_and_deleted_session_releases_it(tmp_path: Path, client: TestClient) -> None:
    repo = mailbox(tmp_path, "repo")
    first = caller(tmp_path, repo)
    second = caller(tmp_path, repo, open_chat=True)
    headers = proof(first)
    sent = client.post(LETTERS, data=pack(repo, guardian=None), files=PARTS, headers=headers)
    assert sent.status_code == 200, sent.json()
    identifier = sent.json()["letter_id"]
    letter = f"{LETTERS}/{identifier}"
    for launch in (first, second):
        assert client.get(LETTERS, headers=proof(launch)).json() == []
        assert client.get(letter, headers=proof(launch)).status_code == 404
        assert client.post(f"{letter}/take", headers=proof(launch)).status_code == 404

    sessions = SessionStore(tmp_path)
    reads = Reads(sessions, first)
    key = find_place(repo, tmp_path).key
    reads.record(key, "read-tag", reads.generation)
    assert client.post(f"{letter}/take", headers=headers).json()["envelope"]["state"] == "taken"
    launch_path(tmp_path, first.launch_id).unlink()
    assert client.get(LETTERS, headers=headers).status_code == 403

    reads = Reads(sessions, second)
    reads.record(key, "read-tag", reads.generation)
    assert client.get(letter, headers=proof(second)).json()["envelope"]["state"] == "taken"
    assert client.post(f"{letter}/take", headers=proof(second)).status_code == 409
    assert client.post(f"{letter}/put-back", headers=proof(second)).status_code == 204
    assert client.post(f"{letter}/take", headers=proof(second)).json()["envelope"]["taken_session"] == second.session_id
    sessions.delete(second.session_id)
    assert client.get(LETTERS, headers=proof(second)).status_code == 403
    resumed = caller(tmp_path, repo, session=sessions.read(first.session_id))
    reads = Reads(sessions, resumed)
    reads.record(key, "read-tag", reads.generation)
    assert client.get(LETTERS, headers=proof(resumed)).json()[0]["state"] == "new"


def test_rejects_unauthenticated_members_bad_headers_and_forged_authority(tmp_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = mailbox(tmp_path, "repo")
    launch = caller(tmp_path, repo)
    headers = proof(launch)
    assert client.get(LETTERS).status_code == 403
    assert client.get(LETTERS, headers=[(CALL_HEADER, launch.call_id)] * 2).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Authorization": "Bearer wrong"}).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Origin": ""}).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Host": "localhost:9090"}).status_code == 403
    with monkeypatch.context() as env:
        env.setenv("LEGION_ROLE", "member")
        assert client.get(LETTERS, headers=headers).status_code == 403
    assert client.post(LETTERS, data=pack(repo, authority="owner command"), files=PARTS, headers=headers).status_code == 400
    assert client.post(LETTERS, data=pack(tmp_path / "unknown"), files=PARTS, headers=headers).status_code == 400
    assert client.post(LETTERS, headers={**headers, "Content-Type": "multipart/form-data"}).status_code == 400
    assert client.post(LETTERS, headers={**headers, "Content-Type": "multipart/form-data; boundary=b", "Content-Length": "bad"}).status_code == 400


@pytest.mark.parametrize("failure", ["truncated", "disconnected", "revoked"])
def test_broken_upload_leaves_nothing(tmp_path: Path, app: FastAPI, state: ServiceState, failure: str) -> None:
    repo = mailbox(tmp_path, "repo")
    launch = caller(tmp_path, repo)
    request = httpx.Request("POST", f"http://{state.address}{LETTERS}", data=pack(repo), files=PARTS)
    headers = {"Authorization": state.authorization, **proof(launch), "Content-Type": request.headers["content-type"]}
    payload = request.read()
    start = payload.index(PARTS["note"]) + 1

    async def body() -> AsyncIterator[bytes]:
        yield payload[:start]
        assert list((tmp_path / ".legion/service/post").glob("stage-*"))
        if failure == "revoked":
            launch_path(tmp_path, launch.launch_id).unlink()
            yield payload[start:]
        elif failure == "disconnected":
            raise httpx.ReadError("fixture connection closed")

    async def check() -> None:
        if failure == "disconnected":
            iterator = aiter(body())

            async def receive() -> dict[str, Any]:
                try:
                    return {"type": "http.request", "body": await anext(iterator), "more_body": True}
                except httpx.ReadError:
                    return {"type": "http.disconnect"}

            await exchange(app, state, "POST", LETTERS, headers, receive, expect=400)
        else:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{state.address}") as door:
                response = await door.post(LETTERS, headers=headers, content=body())
                assert response.status_code == (403 if failure == "revoked" else 400), response.json()

    asyncio.run(check())
    assert not list((tmp_path / ".legion/service/post").glob("*-*"))


async def exchange(
    app: FastAPI,
    state: ServiceState,
    method: str,
    path: str,
    headers: dict[str, str],
    receive: Receive,
    *,
    expect: int = 200,
    digest: Any = None,
) -> bytearray:
    result = bytearray()

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            assert message["status"] == expect
        elif message["type"] == "http.response.body":
            chunk = message.get("body", b"")
            if digest is None:
                result.extend(chunk)
            else:
                digest.update(chunk)

    await app(
        {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "scheme": "http",
            "method": method,
            "path": path,
            "query_string": b"",
            "headers": [(name.lower().encode(), value.encode()) for name, value in {"Host": state.address, **headers}.items()],
        },
        receive,
        send,
    )
    return result


def measure_transfer(app: FastAPI, state: ServiceState, home: Path, size: int) -> dict[str, float]:
    repo = mailbox(home, "repo")
    headers = {"Authorization": state.authorization, **proof(caller(home, repo))}
    block = b"post" * (32 * 1024)
    expected = hashlib.sha256()
    for offset in range(0, size, len(block)):
        expected.update(block[: min(len(block), size - offset)])
    attachments = [{"part_id": "note", "display_name": "file.bin", "size": size, "digest": expected.hexdigest()}]
    for index in range(17):
        attachments.append({"part_id": f"empty-{index}", "display_name": "empty", "size": 0, "digest": hashlib.sha256(b"").hexdigest()})
    metadata = json.dumps({"destination": {"guardian": "keeper"}, "message_id": "large", "manifest": {"text": "", "parts": attachments}})

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def body() -> AsyncIterator[bytes]:
        yield f'--b\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n{metadata}\r\n'.encode()
        for part in attachments:
            yield f'--b\r\nContent-Disposition: form-data; name="{part["part_id"]}"; filename="part"\r\n\r\n'.encode()
            if part["size"]:
                for offset in range(0, size, len(block)):
                    yield block[: min(len(block), size - offset)]
            yield b"\r\n"
        yield b"--b--\r\n"

    async def transfer() -> dict[str, float]:
        iterator = aiter(body())

        async def upload() -> dict[str, Any]:
            chunk = await anext(iterator, b"")
            return {"type": "http.request", "body": chunk, "more_body": bool(chunk)}

        tracemalloc.start()
        try:
            start = perf_counter()
            result = await exchange(app, state, "POST", LETTERS, {**headers, "Content-Type": "multipart/form-data; boundary=b"}, upload)
            uploaded = perf_counter()
            _, upload_peak = tracemalloc.get_traced_memory()
            tracemalloc.reset_peak()
            path = f"{LETTERS}/{json.loads(result)['letter_id']}/files/note"
            observed = hashlib.sha256()
            await exchange(app, state, "GET", path, headers, receive, digest=observed)
            downloaded = perf_counter()
            _, download_peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        assert observed.digest() == expected.digest()
        return {"upload_seconds": uploaded - start, "download_seconds": downloaded - uploaded, "upload_peak": upload_peak, "download_peak": download_peak}

    return asyncio.run(transfer())


def test_streams_a_file_larger_than_the_memory_budget(tmp_path: Path, app: FastAPI, state: ServiceState) -> None:
    measurements = measure_transfer(app, state, tmp_path, 72 * 1024**2)
    assert measurements["upload_peak"] < 8 * 1024**2
    assert measurements["download_peak"] < 8 * 1024**2


def test_failed_post_leaves_management_available(tmp_path: Path, state: ServiceState) -> None:
    repo = mailbox(tmp_path, "repo")
    stores = Stores(tmp_path)
    stopped = []
    with MailStore(tmp_path, session_exists=stores.sessions.session_exists):
        pass
    (tmp_path / ".legion/service/post/index.sqlite3").write_bytes(b"damaged index")
    with (
        PostDoor.open(stores, lambda: MailStore(tmp_path, session_exists=stores.sessions.session_exists)) as post,
        TestClient(make_app(state, lambda: stopped.append(True), post), base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client,
    ):
        assert client.get(LETTERS, headers=proof(caller(tmp_path, repo))).status_code == 503
        assert client.get("/status").json()["post_available"] is False
        assert client.post("/stop").status_code == 204
        assert stopped == [True]
