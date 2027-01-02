# Swagger, ReDoc and the description: who reads them, what their switches do, and what the keys open on the service's own address.
import asyncio
import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest
import webbrowser
from cli_runner import run
from fastapi.testclient import TestClient
from legion.core._home import settings_path
from legion.host._commands import HostCommands
from legion.host._health import Health
from legion.host._host_client import HostClient
from legion.host._service_state import ServiceState
from legion.services.dashboard._tokens import TokenStore
from legion.services.post.channels import Capabilities
from legion.services.post.letters import PostServices
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores
from missing_safe import MissingSafe
from post_fixtures import open_test_app, open_test_post
from pydantic import SecretStr
from starlette.types import ASGIApp, Message, Scope
from test_post_door import answer_view, browser_view_key, save_question

SWAGGER = ("/swagger", "/swagger/swagger-ui.css", "/swagger/swagger-ui-bundle.js")
REDOC = ("/redoc", "/redoc/redoc.standalone.js")
ADDRESSES = (*SWAGGER, *REDOC, "/openapi.json")


@pytest.fixture
def state() -> ServiceState:
    return ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))


@pytest.fixture
def own(state: ServiceState) -> dict[str, str]:
    return {"Origin": f"http://{state.address}"}


@pytest.fixture
def post(tmp_path: Path) -> Iterator[PostServices]:
    with open_test_post(tmp_path, session_exists=lambda _: True) as services:
        yield services


@pytest.fixture
def browser(tmp_path: Path, state: ServiceState, post: PostServices) -> Iterator[TestClient]:
    with (
        open_test_app(state, lambda: None, Stores(tmp_path), post, safe=MissingSafe()) as app,
        TestClient(app, base_url=f"http://{state.address}") as client,
    ):
        yield client


def switch(home: Path, **switches: bool) -> None:
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schemaVersion": 1, "agents": [], **switches}), encoding="utf-8")


def bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_the_pages_open_without_a_key_on_this_computer_only(browser: TestClient, own: dict[str, str]) -> None:
    for address in ADDRESSES:
        assert browser.get(address).status_code == 200, address
        for headers in ({"Host": "device.example"}, own, {"Origin": "https://foreign.example"}):
            refused = browser.get(address, headers=headers)
            assert (refused.status_code, refused.content) == (403, b""), (address, headers)
        assert browser.post(address).status_code == 403
    assert set(browser.get("/openapi.json").json()["components"]["securitySchemes"]) == {"Dashboard", "Your program"}


@pytest.mark.parametrize("address", ["/swagger", "/redoc"])
def test_a_page_loads_only_from_the_service_and_runs_only_its_own_scripts(browser: TestClient, address: str) -> None:
    page = browser.get(address)
    policy = page.headers["content-security-policy"]
    assert policy.startswith("default-src 'none'; connect-src 'self';")
    nonce = re.search(r"script-src 'nonce-([0-9a-f]+)';", policy)
    assert nonce is not None
    scripts = re.findall(r"<script([^>]*)>", page.text)
    assert scripts
    assert all(f'nonce="{nonce[1]}"' in attributes for attributes in scripts)
    loaded = re.findall(r'(?:src|href)="([^"]*)"', page.text)
    assert loaded
    assert all(value.startswith("/") or value == "data:," for value in loaded)
    # With no-referrer a browser would send "Origin: null" with a POST of the page.
    assert page.headers["referrer-policy"] == "same-origin"


@pytest.mark.parametrize("swagger", [True, False])
@pytest.mark.parametrize("redoc", [True, False])
def test_a_switch_counts_at_once_and_off_answers_404(tmp_path: Path, browser: TestClient, state: ServiceState, swagger: bool, redoc: bool) -> None:
    assert all(browser.get(address).status_code == 200 for address in ADDRESSES)
    switch(tmp_path, swagger=swagger, redoc=redoc)
    open_now = {**dict.fromkeys(SWAGGER, swagger), **dict.fromkeys(REDOC, redoc), "/openapi.json": swagger or redoc}
    for headers in ({}, {"Authorization": state.authorization}, bearer("ps-fixture")):
        for address, on in open_now.items():
            assert browser.get(address, headers=headers).status_code == (200 if on else 404), address
            assert browser.get(address, headers=headers | {"Host": "device.example"}).status_code == 403, address


def test_unreadable_settings_open_no_page(tmp_path: Path, browser: TestClient) -> None:
    assert browser.get("/swagger").status_code == 200
    settings_path(tmp_path).parent.mkdir(parents=True, exist_ok=True)
    settings_path(tmp_path).write_text("not json", encoding="utf-8")
    assert browser.get("/swagger").status_code == 404


def test_a_token_opens_on_the_own_address_what_it_opens_elsewhere(tmp_path: Path, browser: TestClient, own: dict[str, str]) -> None:
    session = Stores(tmp_path).sessions.create_session("river", "claude", "claude-a", tmp_path)
    save_question(SessionStore(tmp_path), session.id)
    tokens = TokenStore(tmp_path)
    reader = bearer(tokens.create("Phone", "read").text)
    writer = bearer(tokens.create("Tablet", "read and answer").text)
    [need] = answer_view(browser, reader)["data"]["needs"]
    body = {"need": need["id"], "answer": 0, "confirmed": need["confirmed"]}

    assert browser.get("/dashboard/limits", headers=reader).status_code in {200, 202}
    assert browser.get("/dashboard/file?place=missing", headers=reader).status_code == 404
    letter = browser.get("/dashboard/letter", params={"id": "0" * 32}, headers=reader)
    assert (letter.status_code, letter.json()["code"]) == (404, "missing")
    ticket = browser.post("/dashboard/diagram", headers=reader | own)
    assert ticket.status_code == 200
    page = {"page": ticket.json()["box"]}
    assert browser.get("/dashboard/box", params=page, headers={"Host": "device.example"}).status_code == 403
    assert browser.get("/dashboard/box", params=page).status_code == 200
    for origin in ({}, {"Origin": "https://foreign.example"}, {"Origin": "null"}):
        assert browser.post("/dashboard/diagram", headers=reader | origin).status_code == 403
    assert browser.get("/dashboard/view", headers=reader | own).status_code == 403
    assert browser.post("/dashboard/answer", json=body, headers=reader | own).status_code == 403
    assert browser.post("/dashboard/answer", json=body, headers=writer | {"Origin": "https://foreign.example"}).status_code == 403
    assert browser.post("/dashboard/answer", json=body, headers=writer | own | {"Host": "device.example"}).status_code == 403
    assert browser.post("/dashboard/answer", json=body, headers=writer | own).status_code == 204
    # The star, the owner's own addresses and the program's stay closed to a token.
    assert browser.post("/dashboard/pin", json={"place": "shop/artifacts/notes", "pinned": True}, headers=writer | own).status_code == 403
    assert browser.get("/status", headers=writer).status_code == 403
    assert browser.get("/channel", headers=writer).status_code == 401


def test_a_program_key_works_from_the_own_page_and_from_no_other(browser: TestClient, post: PostServices, own: dict[str, str]) -> None:
    capabilities = Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"}))
    key = bearer(post.keys.create("Quill", "simple", capabilities).value)
    letter = {"metadata": (None, json.dumps({"id": "hello-1", "written_at": 1777000000, "manifest": {"text": "Hello"}}), "application/json")}

    def bring(headers: dict[str, str]) -> httpx.Response:
        return browser.post("/channel/letters", files=letter, headers=headers)

    for headers in (key, key | own):
        assert browser.get("/channel", headers=headers).status_code == 200
        assert bring(headers).status_code == 200
    for refused in ({"Origin": "https://foreign.example"}, {"Origin": "null"}, {"Host": "device.example"}):
        assert browser.get("/channel", headers=key | refused).status_code == 403
        assert bring(key | own | refused).status_code == 403
    assert bring(own).status_code == 401
    assert browser.get("/dashboard/view", headers=key).status_code == 403


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Mock:
    browser = Mock(return_value=True)
    monkeypatch.setattr(webbrowser, "open", browser)
    monkeypatch.delenv("LEGION_ROLE", raising=False)
    monkeypatch.delenv("LEGION_TASK", raising=False)
    return browser


@pytest.mark.parametrize(("command", "title"), [("swagger", "Swagger"), ("redoc", "ReDoc")])
def test_a_command_opens_the_page_of_the_running_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: Mock, capsys: pytest.CaptureFixture[str], command: str, title: str) -> None:
    url = f"http://127.0.0.1:9090/{command}"
    monkeypatch.setattr(HostClient, "page_url", Mock(return_value=url))
    assert run(["--home", str(tmp_path), command]) == 0
    opened.assert_called_once_with(url)
    assert f"Opened {title} at {url}" in capsys.readouterr().out


@pytest.mark.parametrize("command", ["swagger", "redoc"])
def test_a_command_says_how_to_start_the_service_when_it_is_stopped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: Mock, capsys: pytest.CaptureFixture[str], command: str) -> None:
    register = Mock()
    monkeypatch.setattr(HostCommands, "register", register)
    assert run(["--home", str(tmp_path), "dashboard"]) == 1
    said = capsys.readouterr().err.splitlines()[0]
    assert run(["--home", str(tmp_path), command]) == 1
    assert capsys.readouterr().err.splitlines() == [said.replace("The dashboard needs", "This page needs")]
    register.assert_not_called()
    opened.assert_not_called()


@pytest.mark.parametrize(("command", "title"), [("swagger", "Swagger"), ("redoc", "ReDoc")])
def test_a_command_for_a_switched_off_page_says_where_to_turn_it_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, opened: Mock, capsys: pytest.CaptureFixture[str], command: str, title: str
) -> None:
    switch(tmp_path, **{command: False})
    page_url = Mock()
    monkeypatch.setattr(HostClient, "page_url", page_url)
    assert run(["--home", str(tmp_path), command]) == 1
    assert f"Options → Service → {title}" in capsys.readouterr().err
    page_url.assert_not_called()
    opened.assert_not_called()


def send_without_end(app: ASGIApp, path: str, headers: dict[str, str]) -> tuple[int, dict]:
    # A chunked body that never finishes. The test client would read it to its end first, so the app is called directly.
    sent: list[Message] = []
    chunks = 0

    async def receive() -> Message:
        nonlocal chunks
        chunks += 1
        assert chunks < 100, "the service still reads"
        return {"type": "http.request", "body": b"x" * 16384, "more_body": True}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http", "path": path, "query_string": b"", "root_path": ""}
    scope["headers"] = [(name.lower().encode(), value.encode()) for name, value in headers.items()]

    async def call() -> None:
        await app(scope, receive, send)

    asyncio.run(call())
    return sent[0]["status"], json.loads(b"".join(message.get("body", b"") for message in sent[1:]))


@pytest.mark.parametrize(("path", "key"), [("/dashboard/answer", "token"), ("/dashboard/answer", "view"), ("/dashboard/pin", "view")])
def test_a_body_that_does_not_end_is_refused_while_it_arrives(tmp_path: Path, browser: TestClient, state: ServiceState, own: dict[str, str], path: str, key: str) -> None:
    text = TokenStore(tmp_path).create("Tablet", "read and answer").text if key == "token" else browser_view_key(browser, {"Authorization": state.authorization})
    status, body = send_without_end(browser.app, path, bearer(text) | own | {"Host": state.address, "Content-Type": "application/json"})
    assert (status, body["code"]) == (413, "too_large")


def test_the_pages_are_not_handed_to_another_site(browser: TestClient) -> None:
    for address in ADDRESSES:
        assert browser.get(address).headers["cross-origin-resource-policy"] == "same-origin", address
    assert "media-src" not in browser.get("/swagger").headers["content-security-policy"]
