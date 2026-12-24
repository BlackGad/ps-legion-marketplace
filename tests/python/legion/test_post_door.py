import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.core._launch_record import GuardianLaunch, launch_path
from legion.core._launch_writer import publish_launch
from legion.host._door import make_app
from legion.host._health import Health
from legion.host._post_door import PostDoor
from legion.host._service_state import ServiceState
from legion.services.post import MailStore
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores
from post_fixtures import (
    LAUNCH_HEADER,
    LETTERS,
    PARTS,
    launch,
    mailbox,
    pack,
)
from pydantic import SecretStr


@pytest.fixture
def state() -> ServiceState:
    return ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))


@pytest.fixture
def app(tmp_path: Path, state: ServiceState) -> Iterator[FastAPI]:
    with PostDoor.open(Stores(tmp_path), lambda: MailStore(tmp_path)) as post:
        yield make_app(state, lambda: None, post)


@pytest.fixture
def client(app: FastAPI, state: ServiceState) -> Iterator[TestClient]:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as door:
        yield door


def test_guardian_exchanges_a_pack_via_the_door(tmp_path: Path, client: TestClient) -> None:
    source = mailbox(tmp_path, "source")
    target = mailbox(tmp_path, "target")
    sender = {LAUNCH_HEADER: launch(tmp_path, source)}
    sent = client.post(LETTERS, data=pack(target), files=PARTS, headers=sender)
    assert sent.status_code == 200
    letter = f"{LETTERS}/{sent.json()['letter_id']}"
    assert client.get(letter, headers=sender).status_code == 404
    for result in ("delivered", "handled"):
        assert client.post(f"{letter}/{result}", headers=sender).status_code == 404
    assert client.post(LETTERS, data=pack(target, message_id="reply", reply_to=letter.rsplit("/", 1)[1]), files=PARTS, headers=sender).status_code == 404

    recipient = {LAUNCH_HEADER: launch(tmp_path, target)}
    pending = client.get(LETTERS, headers=recipient).json()
    assert pending[0]["authority"] == "information"
    assert client.get(LETTERS, params={"after": pending[0]["sequence"], "limit": 1}, headers=recipient).json() == []
    fetched = client.get(letter, headers=recipient)
    assert fetched.status_code == 200
    assert b"\x00\xff\n" in fetched.content
    assert client.post(f"{letter}/handled", headers=recipient).status_code == 409
    delivered = client.post(f"{letter}/delivered", headers=recipient).json()
    assert delivered["delivered_at"] is not None
    assert delivered["delivered_by"] != recipient[LAUNCH_HEADER]
    handled = client.post(f"{letter}/handled", headers=recipient)
    assert handled.json()["handled_at"] is not None
    assert client.post(f"{letter}/handled", headers=recipient).json() == handled.json()
    assert client.get(LETTERS, headers=recipient).json() == []


def test_publish_failure_refuses_the_letter_and_allows_retry(tmp_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = mailbox(tmp_path, "repo")
    headers = {LAUNCH_HEADER: launch(tmp_path, repo)}
    rename = Path.rename

    def fail_after_rename(path: Path, target: Path) -> Path:
        published = rename(path, target)
        if path.name.startswith("stage-") and published.name.startswith("pack-"):
            raise OSError("simulated publication failure")
        return published

    with monkeypatch.context() as fault:
        fault.setattr(Path, "rename", fail_after_rename)
        refused = client.post(LETTERS, data=pack(repo), files=PARTS, headers=headers)

    assert refused.status_code == 503
    assert client.get(LETTERS, headers=headers).json() == []
    retry = client.post(LETTERS, data=pack(repo), files=PARTS, headers=headers)
    assert retry.status_code == 200
    assert [letter["letter_id"] for letter in client.get(LETTERS, headers=headers).json()] == [retry.json()["letter_id"]]


@pytest.mark.parametrize("mode", ["missing", "member", "pairing", "generic"])
def test_door_requires_a_guardian_launch_note(tmp_path: Path, client: TestClient, mode: str) -> None:
    repo = mailbox(tmp_path, "repo")
    headers = {} if mode == "missing" else {LAUNCH_HEADER: launch(tmp_path, repo, mode=mode)}
    for verb, path in (("GET", LETTERS), ("GET", f"{LETTERS}/letter"), ("POST", LETTERS), ("POST", f"{LETTERS}/letter/delivered"), ("POST", f"{LETTERS}/letter/handled")):
        assert client.request(verb, path, headers=headers).status_code == 403


def test_door_reports_a_deleted_session(tmp_path: Path, client: TestClient) -> None:
    repo = mailbox(tmp_path, "repo")
    identifier = "a" * 32
    session = SessionStore(tmp_path).create_session("keeper", "codex", "fixture-account", repo)
    publish_launch(
        launch_path(tmp_path, identifier),
        GuardianLaunch(
            session.conversations[0].tool,
            session.conversations[0].account,
            identifier,
            guardian=session.guardian,
            repo=repo,
            channel="",
            session_id=session.id,
            conversation_id=session.conversations[0].id,
        ),
    )
    SessionStore(tmp_path).delete(session.id)
    refused = client.get(LETTERS, headers={LAUNCH_HEADER: identifier})
    assert refused.status_code == 403
    assert refused.json() == {"detail": f"Session {session.id} was removed."}


def test_door_rejects_bad_headers_and_forged_authority(tmp_path: Path, client: TestClient) -> None:
    repo = mailbox(tmp_path, "repo")
    identifier = launch(tmp_path, repo)
    headers = {LAUNCH_HEADER: identifier}
    assert client.get(LETTERS, headers=[(LAUNCH_HEADER, identifier)] * 2).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Authorization": "Bearer wrong"}).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Origin": ""}).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Host": "localhost:9090"}).status_code == 403
    for extra in ({"authority": "owner command"}, {"source": "forged"}):
        denied = client.post(LETTERS, data=pack(repo, **extra), files=PARTS, headers=headers)
        assert denied.status_code == 400
        assert denied.json() == {"detail": "Invalid Post metadata or part ID"}
    assert client.post(LETTERS, data=pack(tmp_path / "unknown"), files=PARTS, headers=headers).status_code == 400
    assert client.post(LETTERS, headers={**headers, "Content-Type": "multipart/form-data"}).status_code == 400
    assert client.post(LETTERS, headers={**headers, "Content-Type": "multipart/form-data; boundary=b", "Content-Length": "bad"}).status_code == 400
    request = client.build_request("POST", LETTERS, files=PARTS, data=pack(repo))
    boundary = request.headers["content-type"]
    part = PARTS["note"]
    truncated = request.read().split(part, 1)[0] + part[:1]
    assert client.post(LETTERS, content=truncated, headers={**headers, "Content-Type": boundary}).status_code == 400
    assert client.get(LETTERS, headers=headers).json() == []


def test_door_caps_declared_and_streamed_uploads(tmp_path: Path, app: FastAPI, state: ServiceState) -> None:
    repo = mailbox(tmp_path, "repo")
    headers = {"Authorization": state.authorization, LAUNCH_HEADER: launch(tmp_path, repo), "Content-Type": "multipart/form-data; boundary=b"}

    async def body() -> AsyncIterator[bytes]:
        yield b'--b\r\nContent-Disposition: form-data; name="note"; filename="part"\r\n\r\n'
        chunk = b"x" * (1024 * 1024)
        for _ in range(65):
            yield chunk
        pytest.fail("the door kept reading after the wire limit")

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{state.address}", headers=headers) as door:
            assert (await door.post(LETTERS, headers={"Content-Length": str(65 * 1024**2)})).status_code == 413
            assert (await door.post(LETTERS, content=body())).status_code == 413
            assert (await door.get(LETTERS)).json() == []

    asyncio.run(check())


def test_door_rechecks_launch_after_reading_the_upload(tmp_path: Path, app: FastAPI, state: ServiceState) -> None:
    repo = mailbox(tmp_path, "repo")
    identifier = launch(tmp_path, repo)
    request = httpx.Request("POST", f"http://{state.address}{LETTERS}", data=pack(repo), files=PARTS)
    headers = {"Authorization": state.authorization, LAUNCH_HEADER: identifier, "Content-Type": request.headers["content-type"]}
    payload = request.read()

    async def body() -> AsyncIterator[bytes]:
        yield payload[:100]
        launch_path(tmp_path, identifier).unlink()
        yield payload[100:]

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{state.address}") as door:
            assert (await door.post(LETTERS, headers=headers, content=body())).status_code == 403

    asyncio.run(check())


def test_failed_post_leaves_management_available(tmp_path: Path, state: ServiceState) -> None:
    repo = mailbox(tmp_path, "repo")
    stopped = []
    headers = {"Authorization": state.authorization}
    with MailStore(tmp_path):
        pass
    (tmp_path / ".legion/service/post/index.sqlite3").write_bytes(b"damaged index")
    with (
        PostDoor.open(Stores(tmp_path), lambda: MailStore(tmp_path)) as post,
        TestClient(make_app(state, lambda: stopped.append(True), post), base_url=f"http://{state.address}", headers=headers) as client,
    ):
        assert client.get(LETTERS, headers={LAUNCH_HEADER: launch(tmp_path, repo)}).status_code == 503
        health = client.get("/status")
        assert health.status_code == 200
        assert health.json()["post_available"] is False
        assert client.post("/stop").status_code == 204
        assert stopped == [True]
