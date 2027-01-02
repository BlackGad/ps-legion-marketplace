import asyncio
import errno
import hashlib
import json
import os
import sqlite3
import sys
import tracemalloc
from collections.abc import AsyncIterator, Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, nullcontext
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from threading import (
    Event,
    Thread,
    current_thread,
)
from time import monotonic, perf_counter, time
from typing import Any
from unittest.mock import Mock

import httpx
import pytest
from app_fakes import make_link
from dashboard_home import DashboardHome
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.core._launch_record import GuardianLaunch, launch_path
from legion.core._home import repo_key, settings_path
from legion.core._launch_writer import publish_launch
from legion.core._place import find_place
from legion.core._service_directory import ServiceDirectory
from legion.core._stop_event import registered_launcher
from legion.host import _letter_door
from legion.host._docs_door import PAGES
from legion.host._health import Health
from legion.host._host_client import HostClient, read_service
from legion.host._post_client import PostClient
from legion.host._post_notices import PostNotices
from legion.host._post_summary import TOPICS_LATE
from legion.host._program_events import ProgramEvents
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.host._skill_channels import SkillChannels
from legion.mcp import _inbox_tools
from legion.mcp.server import build
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.artifacts import _file_kinds, _packs
from legion.services import limits
from legion.services.dashboard._tokens import TokenStore
from legion.services.limits.limit_probes import LimitRow, Measurement, ProbeError
from legion.services.post.channels import (
    Capabilities,
    Channel,
    OutsideMessage,
    Result,
    Topic,
)
from legion.services.post.letters import (
    Attachment,
    InboxListing,
    InboxRequest,
    InboxSelection,
    Mailbox,
    Manifest,
    OwnerInbox,
    PostCode,
    PostError,
    PostServices,
    Reader,
)
from legion.services.repository._guard import guard
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores
from legion.services.status import status
from missing_safe import MissingSafe
from mcp.shared.memory import create_connected_server_and_client_session
from post_fixtures import (
    CALL_HEADER,
    LETTERS,
    PARTS,
    TEST_BINDING,
    caller,
    mailbox,
    open_test_app,
    open_test_post,
    pack,
    set_test_channel,
    set_test_topic,
    skill_source,
)
from pydantic import SecretStr
from starlette.types import Message, Receive
from starlette.routing import Mount, Route
from strategy_fixtures import write_json
from test_dashboard import ARTIFACT_NAME, PACK, artifact
from test_owner_answers import question
from waiting import eventually


@pytest.fixture
def state() -> ServiceState:
    return ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))


@pytest.fixture
def notices() -> list[GuardianLaunch]:
    return []


@pytest.fixture
def app(tmp_path: Path, state: ServiceState, monkeypatch: pytest.MonkeyPatch, notices: list[GuardianLaunch], answer_commands: bool) -> Iterator[FastAPI]:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    stores = Stores(tmp_path)

    def wake(launch: GuardianLaunch, pointer: str, _home: Path, _warn) -> bool:
        assert "inbox" in pointer
        assert "fixture private letter" not in pointer
        notices.append(launch)
        return True

    post_notices = PostNotices(stores.sessions, wake, lambda _: True)

    def program_ready(channel: str) -> None:
        if not answer_commands:
            return
        for entry in mail.queue.ready(channel):
            if entry.command is not None:
                topic_id = f"fixture-{entry.topic}" if entry.command.kind == "topic_add" else None
                mail.delivery.record(channel, entry.id, Result(status="done", topic_id=topic_id))

    with (
        open_test_post(tmp_path, session_exists=stores.sessions.session_exists, letter_notice=post_notices.start, answer_notice=post_notices.answer, entries_ready=program_ready) as mail,
        open_test_app(state, lambda: None, stores, mail, safe=MissingSafe(), notices=post_notices) as app,
    ):
        app.state.mail = mail
        yield app


@pytest.fixture
def client(app: FastAPI, state: ServiceState) -> Iterator[TestClient]:
    with TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as door:
        yield door


@pytest.fixture
def generous_summary_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_letter_door, "_OPTIONAL_SECONDS", 10.0)


def proof(launch: GuardianLaunch) -> dict[str, str]:
    return {CALL_HEADER: launch.call_id}


def test_dashboard_opening_codes_expire_and_work_only_once(tmp_path: Path, state: ServiceState) -> None:
    clock = Mock(return_value=10.0)
    with (
        open_test_app(state, lambda: None, Stores(tmp_path), None, safe=MissingSafe(), clock=clock) as app,
        TestClient(app, base_url=f"http://{state.address}") as browser,
    ):
        owner = {"Authorization": state.authorization}
        origin = {"Origin": f"http://{state.address}"}

        def exchange_with(headers: dict[str, str]) -> httpx.Response:
            return browser.post("/dashboard/key", headers=origin | headers)

        grant = browser.post("/dashboard/code", headers=owner)
        assert grant.status_code == 200
        assert set(grant.json()) == {"code"}
        assert grant.headers["cache-control"] == "no-store"
        opening = {"Authorization": "Bearer " + grant.json()["code"]}
        for path in ("/dashboard", "/dashboard/code", "/dashboard/view", "/status"):
            assert browser.get(path, headers=opening).status_code == 403
        for headers in ({}, owner, {"Authorization": "Bearer dc-wrong"}):
            assert exchange_with(headers).status_code == 403
        assert browser.get("/dashboard/key", headers=opening).status_code == 403
        assert browser.post("/dashboard/key", headers=opening).status_code == 403
        assert exchange_with(opening | {"Origin": "https://foreign.example"}).status_code == 403
        assert exchange_with(opening | {"Host": "elsewhere.invalid"}).status_code == 403
        clock.return_value = 39.9
        exchange = exchange_with(opening)
        assert exchange.status_code == 200
        assert exchange.headers["cache-control"] == "no-store"
        assert exchange_with(opening).status_code == 403
        clock.return_value = 40
        expired = browser.post("/dashboard/code", headers=owner).json()["code"]
        clock.return_value = 70
        assert exchange_with({"Authorization": f"Bearer {expired}"}).status_code == 403
        codes = [browser.post("/dashboard/code", headers=owner).json()["code"] for _ in range(9)]
        assert exchange_with({"Authorization": f"Bearer {codes[0]}"}).status_code == 403
        assert exchange_with({"Authorization": f"Bearer {codes[1]}"}).status_code == 200


def browser_view_key(browser: TestClient, owner: dict[str, str] | None = None) -> str:
    code = browser.post("/dashboard/code", headers=owner).json()["code"]
    origin = str(browser.base_url).rstrip("/")
    exchange = browser.post("/dashboard/key", headers={"Authorization": f"Bearer {code}", "Origin": origin})
    assert exchange.status_code == 200
    return exchange.json()["key"]


def test_browser_dashboard_keeps_listed_project_without_roadmap(tmp_path: Path, state: ServiceState) -> None:
    place = DashboardHome(tmp_path)
    shop = tmp_path / "shop"
    shop.mkdir()
    place.run("form", "river", shop, "Build form")
    with (
        open_test_app(state, lambda: None, place.stores, None, safe=MissingSafe()) as app,
        TestClient(app, base_url=f"http://{state.address}") as browser,
    ):
        key = browser_view_key(browser, {"Authorization": state.authorization})
        response = browser.get("/dashboard/view", params={"place": repo_key(shop)}, headers={"Authorization": f"Bearer {key}"})
        assert response.status_code == 200
        data = response.json()["data"]
        assert "project" not in data
        assert data["projects"][0]["name"] == "shop"
        assert data["runs"][0]["title"] == "Build form"


def test_browser_dashboard_has_its_own_view_key(tmp_path: Path, app: FastAPI, state: ServiceState) -> None:
    project = mailbox(tmp_path, "shop")
    launch = caller(tmp_path, project, open_chat=True)
    sessions = SessionStore(tmp_path)
    reads = Reads(sessions, launch)
    reads.record(str(project), "tag", reads.generation, repository=project)
    sessions.rename_session(launch.session_id, "<b>Work</b>")
    with TestClient(app, base_url=f"http://{state.address}") as browser:
        owner = {"Authorization": state.authorization}
        post: PostServices = app.state.mail
        destination = Mailbox(repository=project, guardian="missing")
        with post.letters.upload(Reader("keeper", "fixture", "fixture"), destination, "fixture-letter", Manifest(text="Fixture private first line")) as upload:
            pass
        removed = caller(tmp_path, project, open_chat=True)
        assert upload.letter_id is not None
        post.letters.take(Reader("missing", removed.session_id, removed.conversation_id), upload.letter_id)
        sessions.delete(removed.session_id)
        caps = Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"}))
        program = post.keys.create("Quill", "simple", caps)
        own_program = {"Authorization": f"Bearer {program.value}"}
        view_key = browser_view_key(browser, owner)
        view = {"Authorization": f"Bearer {view_key}"}
        page = browser.get("/dashboard")
        assert page.status_code == 200
        assert page.headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
        assert "'nonce-" in page.headers["content-security-policy"]
        assert view_key not in page.text
        assert "set-cookie" not in page.headers
        for headers in ({}, owner, own_program, {"Authorization": "Bearer wrong"}):
            assert browser.get("/dashboard/view", headers=headers).status_code == 403
        for headers in ({}, own_program):
            assert browser.post("/dashboard/code", headers=headers).status_code == 403
        assert browser.get("/dashboard", headers=own_program).status_code == 403
        for path in ("/dashboard", "/dashboard/code", "/dashboard/key", "/status", "/dashboard/view/"):
            assert browser.get(path, headers=view, follow_redirects=False).status_code == 403
        assert browser.post("/stop", headers=view).status_code == 403
        assert browser.get("/channel/events", headers=view).status_code == 401
        assert browser.post("/post/owner/inbox", headers=view).status_code == 403
        for path, auth in (("/dashboard", {}), ("/dashboard/view", view), ("/dashboard/code", owner)):
            assert browser.get(path, headers=auth | {"Origin": f"http://{state.address}"}).status_code == 403
        overview = browser.get("/dashboard/view", headers=view)
        assert overview.status_code == 200
        letter = post.index.lookup(upload.letter_id)
        assert letter is not None
        assert letter["state"] == "new"
        assert overview.headers["cache-control"] == "no-store"
        assert "innerHTML" not in page.text
        assert "textContent" in page.text
        assert ".split > .state, .pill { flex:none; white-space:nowrap }" in page.text
        assert 'id="nav-edge"' in page.text
        assert "<dialog" not in page.text
        assert "--running:" in page.text
        assert overview.headers["content-type"] == "application/json"
        assert overview.json()["ok"]
        data = overview.json()["data"]
        display = overview.json()["display"]
        assert display["known"]
        assert display["work"][f"letter:{upload.letter_id}"] == {"age": "just now"}
        (chat,) = (work for key, work in display["work"].items() if key.startswith("chat:"))
        assert {name: chat[name] for name in ("label", "color")} == {"label": "active just now", "color": "done"}
        assert any(chat["title"] == "<b>Work</b>" for guardian in data["guardians"] for chat in guardian["conversations"])
        assert data["letters"][0]["guardian"] == "missing"
        assert data["letters"][0]["project"] == repo_key(project)
        assert data["letters"][0]["first_line"] == "Fixture private first line"
        assert "start" not in data["letters"][0]
        details = browser.get("/dashboard/view", params={"place": repo_key(project)}, headers=view)
        assert details.status_code == 200
        assert details.json()["data"]["project"]["id"] == repo_key(project)
        assert "letters" not in details.json()["data"]["project"]
        assert "is deleted" in details.text
        for page in ("goals", "backlog", "artifacts"):
            child = browser.get("/dashboard/view", params={"place": f"{repo_key(project)}/{page}"}, headers=view)
            assert child.status_code == 200
            assert child.json()["data"]["project"] == details.json()["data"]["project"]
        for unknown in (f"{repo_key(project)}/unknown", f"{repo_key(project)}/goals/extra", f"{repo_key(project)}/goals/", "unknown", project.name, str(project)):
            assert browser.get("/dashboard/view", params={"place": unknown}, headers=view).status_code == 404

    with (
        open_test_app(state, lambda: None, Stores(tmp_path), None, safe=MissingSafe()) as restarted,
        TestClient(restarted, base_url=f"http://{state.address}") as browser,
    ):
        assert browser.get("/dashboard/view", headers=view).status_code == 403
        assert browser.get("/dashboard", headers=owner).status_code == 200
        new_key = browser_view_key(browser, owner)
        assert new_key != view_key
        response = browser.get("/dashboard/view", headers={"Authorization": f"Bearer {new_key}"})
        assert response.status_code == 200
        assert "Post storage is unavailable" in response.text


def test_slow_dashboard_leaves_status_and_post_available(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    entered, release = Event(), Event()
    original = OwnerInbox.list

    def slow(inbox: OwnerInbox, query: InboxRequest, *, owner: bool = True) -> InboxListing:
        if not entered.is_set():
            entered.set()
            assert release.wait(5)
        return original(inbox, query, owner=owner)

    monkeypatch.setattr(OwnerInbox, "list", slow)
    view_key = browser_view_key(client)
    view = {"Authorization": f"Bearer {view_key}"}
    with ThreadPoolExecutor(max_workers=3) as requests:
        started = monotonic()
        reading = requests.submit(client.get, "/dashboard/view", headers=view)
        try:
            assert entered.wait(5)
            status_read = requests.submit(client.get, "/status")
            assert status_read.result(timeout=2).status_code == 200
            inbox_read = requests.submit(client.post, "/post/owner/inbox", json={"action": "list"})
            assert inbox_read.result(timeout=2).status_code == 200
            other_tab = requests.submit(client.get, "/dashboard/view", headers=view)
            busy = other_tab.result(timeout=2)
            assert busy.status_code == 202
            assert "Dashboard-Read-Ms" not in busy.headers
        finally:
            release.set()
        response = reading.result(timeout=5)
        assert response.status_code == 200
        assert 0 <= int(response.headers["Dashboard-Read-Ms"]) <= 1000 * (monotonic() - started) + 1


OUTSIDE = "device.example:8443"
TOKEN_READS = {"/dashboard/view", "/dashboard/limits", "/dashboard/file", "/dashboard/letter"}
WRITES = {"/dashboard/pin", "/dashboard/answer", "/dashboard/keep", "/dashboard/letter/change"}
BROWSER_POSTS = WRITES | {"/dashboard/diagram", "/dashboard/key"}


def refused(response: httpx.Response, method: str, status: int, code: str) -> None:
    assert response.status_code == status, (method, response.request.url)
    if method != "HEAD":
        assert set(response.json()) == {"code", "detail"}
        assert response.json()["code"] == code


def check_outside(response: httpx.Response, method: str, address: str, kind: str) -> None:
    program = address == "/channel" or address.startswith("/channel/")
    if method == "GET" and address == "/dashboard":
        assert response.status_code == 200
    elif method == "GET" and address == "/dashboard/box" and kind == "none":
        refused(response, method, 400, "invalid")
    elif method == "GET" and address in TOKEN_READS:
        if kind == "token":
            assert response.status_code in {200, 202, 400, 404}
        else:
            refused(response, method, 401, "unauthorized")
    elif method == "POST" and address in WRITES | {"/dashboard/diagram"}:
        if kind != "token":
            refused(response, method, 401, "unauthorized")
        elif address == "/dashboard/diagram":
            assert response.status_code == 200
        else:
            refused(response, method, 400, "invalid")
    elif program or address in TOKEN_READS | BROWSER_POSTS | {"/dashboard", "/dashboard/code", "/dashboard/box"}:
        refused(response, method, 403, "forbidden")
    else:
        assert (response.status_code, response.content) == (403, b""), (method, address, kind)


def check_own(own: httpx.Response, method: str, address: str, kind: str, has_post: bool) -> None:
    token_route = (address in TOKEN_READS and method == "GET") or (address in WRITES | {"/dashboard/diagram"} and method == "POST")
    if address in PAGES and method == "GET":
        assert own.status_code == 200
    elif kind == "token" and token_route:
        assert own.status_code in {200, 202, 400, 404}
    elif kind == "revoked" and token_route:
        refused(own, method, 401, "unauthorized")
    elif address == "/channel" or address.startswith("/channel/"):
        if not has_post:
            assert own.status_code == 503
        elif kind != "program":
            assert own.status_code == 401
    elif address == "/dashboard" and method == "GET" and kind in {"none", "service"}:
        assert own.status_code == 200
    elif address == "/dashboard/box" and method == "GET" and kind == "none":
        refused(own, method, 400, "invalid")
    else:
        needed = "view" if address in TOKEN_READS | WRITES | {"/dashboard/diagram"} else "service"
        # The opening code alone opens the key, so no key here does.
        if address == "/dashboard/key" and kind == "service" and method == "POST":
            # The guard lets an own origin through and the code store knows no such code.
            assert own.status_code == 403
        elif kind != needed or address == "/dashboard/box":
            if address in TOKEN_READS | BROWSER_POSTS | {"/dashboard", "/dashboard/code", "/dashboard/box"}:
                refused(own, method, 403, "forbidden")
            else:
                assert (own.status_code, own.content) == (403, b""), (method, address, kind)


@pytest.mark.parametrize("has_post", [True, False])
def test_every_route_by_host_and_credential(tmp_path: Path, state: ServiceState, has_post: bool) -> None:
    stores = Stores(tmp_path)
    tokens = TokenStore(tmp_path)
    current = tokens.create("Tablet", "read and answer")
    revoked = tokens.create("Phone", "read")
    tokens.revoke(next(view for view in tokens.list() if view.id == revoked.id))
    events = ProgramEvents()
    with (
        open_test_post(tmp_path, session_exists=lambda _: False) if has_post else nullcontext() as post,
        open_test_app(state, lambda: None, stores, post, events, safe=MissingSafe()) as app,
        TestClient(app, base_url=f"http://{state.address}", follow_redirects=False) as browser,
    ):
        assert browser.portal is not None
        browser.portal.call(events.stop)
        service = {"Authorization": state.authorization}
        view = browser_view_key(browser, service)
        caps = Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"}))
        program = post.keys.create("Quill", "simple", caps).value if post else "ps-fixture"
        credentials = {
            "none": {},
            "service": service,
            **{
                kind: {"Authorization": f"Bearer {key}"}
                for kind, key in {
                    "view": view,
                    "program": program,
                    "token": current.text,
                    "revoked": revoked.text,
                }.items()
            },
        }
        for route in app.routes:
            assert isinstance(route, (Route, Mount))
            methods = (route.methods or {"GET", "POST"}) if isinstance(route, Route) else {"GET", "POST"}
            address = route.path
            for parameter in route.param_convertors:
                if isinstance(route, Mount):
                    address += "/fixture"
                    break
                address = address.replace("{" + parameter + "}", "1")
            for method in methods | {"HEAD"}:
                for kind, auth in credentials.items():
                    outside_origin = {"Origin": f"https://{OUTSIDE}"} if method == "POST" else {}
                    outside = browser.request(method, address, headers=auth | {"Host": OUTSIDE} | outside_origin)
                    check_outside(outside, method, address, kind)
                    origin = {"Origin": f"http://{state.address}"} if address in BROWSER_POSTS and method == "POST" else {}
                    own = browser.request(method, address, headers=auth | origin)
                    check_own(own, method, address, kind, has_post)


@pytest.mark.parametrize("unavailable", [False, True])
def test_outside_rechecks_token_even_when_view_is_busy(tmp_path: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch, unavailable: bool) -> None:
    entered, release = Event(), Event()
    original = OwnerInbox.list

    def slow(inbox: OwnerInbox, query: InboxRequest, *, owner: bool = True) -> InboxListing:
        entered.set()
        assert release.wait(5)
        return original(inbox, query, owner=owner)

    monkeypatch.setattr(OwnerInbox, "list", slow)
    tokens = TokenStore(tmp_path)
    first = tokens.create("Laptop", "read")
    second = tokens.create("Tablet", "read and answer")
    headers = {"Host": OUTSIDE}
    with ThreadPoolExecutor(max_workers=1) as worker:
        reading = worker.submit(client.get, "/dashboard/view", headers=headers | {"Authorization": f"Bearer {first.text}"})
        try:
            assert entered.wait(5)
            busy = client.get("/dashboard/view", headers=headers | {"Authorization": f"Bearer {second.text}"})
            assert busy.status_code == 202
            assert all(view.state == "connected" for view in tokens.list())
            if unavailable:
                (ServiceDirectory(tmp_path).path / "dashboard.sqlite").write_bytes(b"not a database")
            else:
                tokens.revoke(next(view for view in tokens.list() if view.id == first.id))
        finally:
            release.set()
        reply = reading.result(timeout=5)
    if unavailable:
        assert (reply.status_code, reply.json()["code"], reply.headers.get("Legion-Token-Store")) == (503, "unavailable", "unavailable")
    else:
        assert (reply.status_code, reply.json()["code"], reply.headers.get("Legion-Token-Store")) == (401, "unauthorized", None)
        view = client.get("/dashboard/view", headers=headers | {"Authorization": f"Bearer {second.text}"})
        assert view.json()["token"] == {"name": "Tablet", "right": "read and answer"}


def test_outside_authentication_and_forwarding_headers(tmp_path: Path, client: TestClient, state: ServiceState) -> None:
    tokens = TokenStore(tmp_path)
    current = tokens.create("Tablet", "read")
    expired = TokenStore(tmp_path, lambda: time() - 600).create("Old phone", "read")
    old = tokens.create("Phone", "read")
    tokens.change(next(view for view in tokens.list() if view.id == old.id))
    auth = ("Authorization", f"Bearer {current.text}")
    forwarded = {"X-Forwarded-Host": state.address, "X-Forwarded-Proto": "https", "X-Forwarded-For": "127.0.0.1"}
    extra = [("Host", OUTSIDE), *forwarded.items()]
    for path in TOKEN_READS:
        for headers in ([], [auth, auth], [("Authorization", "Bearer lg-short")], *([("Authorization", f"Bearer {token.text}")] for token in (expired, old))):
            denied = client.get(path, headers=extra + headers)
            assert (denied.status_code, denied.json()["code"], denied.headers["cache-control"]) == (401, "unauthorized", "no-store")
        assert client.get(path, headers=[*extra, auth, ("Origin", f"https://{OUTSIDE}")]).status_code == 403
    assert client.get("/status", headers=forwarded | {"Host": OUTSIDE}).status_code == 403
    assert client.get("/status", headers=forwarded | {"Authorization": auth[1]}).status_code == 403
    assert client.get("/status", headers=[("Host", state.address), ("Host", OUTSIDE), ("Authorization", state.authorization)]).status_code == 403
    for scheme in ("http", "https"):
        shell = client.get(f"{scheme}://{OUTSIDE}/dashboard", headers=forwarded | {"Host": OUTSIDE})
        assert 'const outside = "true"' in shell.text
        assert shell.headers["content-security-policy"].split("; ")[-1] == "frame-src 'self'"

    (ServiceDirectory(tmp_path).path / "dashboard.sqlite").write_bytes(b"not a database")
    for path in TOKEN_READS:
        for supplied, expected in (([], 401), ([auth, auth], 401), ([("Authorization", "Bearer lg-short")], 401), ([auth], 503), ([("Authorization", f"Bearer {old.text}")], 503)):
            denied = client.get(path, headers=extra + supplied)
            assert (denied.status_code, denied.json()["code"], denied.headers["cache-control"]) == (expected, {401: "unauthorized", 503: "unavailable"}[expected], "no-store")
            assert denied.headers.get("Legion-Token-Store") == ("unavailable" if expected == 503 else None)
    assert client.get("/status").status_code == 200
    assert client.get("/dashboard/view", headers={"Authorization": f"Bearer {browser_view_key(client)}"}).status_code == 200


def test_outside_can_sign_in_after_the_store_is_unlocked(tmp_path: Path, client: TestClient) -> None:
    current = TokenStore(tmp_path).create("Tablet", "read")
    headers = {"Host": OUTSIDE, "Authorization": f"Bearer {current.text}"}
    with closing(sqlite3.connect(ServiceDirectory(tmp_path).path / "dashboard.sqlite")) as other:
        other.execute("BEGIN IMMEDIATE")
        busy = client.get("/dashboard/view", headers=headers)
        assert (busy.status_code, busy.json()["code"], busy.headers.get("Legion-Token-Store")) == (503, "unavailable", "unavailable")
    assert client.get("/dashboard/view", headers=headers).status_code == 200


def test_live_limits_share_a_read_and_keep_last_values_on_failure(tmp_path: Path, state: ServiceState, monkeypatch: pytest.MonkeyPatch) -> None:
    names = ["codex-a", "codex-b", "codex-c", "codex-d"]
    config = settings_path(tmp_path)
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps({"schemaVersion": 1, "agents": [{"id": name, "tool": "codex", "configDir": str(tmp_path / name), "command": sys.executable} for name in names]}),
        encoding="utf-8",
    )
    entered, release = Event(), Event()
    clock = Mock(return_value=10.0)
    calls = 0

    reset_at = datetime(2030, 1, 1, tzinfo=UTC)

    def probe(*_args: object, **_options: object) -> Measurement:
        nonlocal calls
        calls += 1
        if calls == 1:
            entered.set()
            assert release.wait(5)
        if calls == 4:
            raise ProbeError("unreadable reply")
        rows = [LimitRow(window="7d", used="82%", reset_at=reset_at)] if calls < 3 else [LimitRow(window="7d", used="60%")]
        rows.append(LimitRow(window="paid", used="11%") if calls < 3 else LimitRow(window="paid", status="paid usage off"))
        return Measurement(rows, time(), {}, identity=["fixture-shared"] if calls < 3 else None)

    monkeypatch.setattr(limits, "probe", probe)
    route = "/dashboard/limits"
    with (
        open_test_app(state, lambda: None, Stores(tmp_path), None, safe=MissingSafe(), clock=clock) as app,
        TestClient(app, base_url=f"http://{state.address}") as browser,
    ):
        owner = {"Authorization": state.authorization}
        headers = {"Authorization": f"Bearer {browser_view_key(browser, owner)}"}
        assert browser.get(route, headers=owner).status_code == 403
        assert browser.get(route, headers=headers | {"Origin": f"http://{state.address}"}).status_code == 403

        def read() -> httpx.Response:
            return browser.get(route, headers=headers)

        try:
            assert read().status_code == 202
            assert entered.wait(5)
            assert read().status_code == 202
            assert browser.get("/dashboard/view", headers=headers).status_code == 200
        finally:
            release.set()
        eventually(lambda: read().status_code == 200, "browser limits finish")
        first = read()
        assert first.headers["cache-control"] == "no-store"
        answer = first.json()
        shared, separate, unknown = answer["subscriptions"]
        assert (shared["name"], shared["status"], shared["reason"]) == (names[0], None, None)
        (week,) = shared["windows"]
        assert (week["label"], week["percent"], week["role"]) == ("Week", 18, "low")
        assert datetime.fromisoformat(week["reset_at"]) == reset_at
        assert week["reset"]
        assert week["reset_note"] is None
        (without_reset,) = separate["windows"]
        assert without_reset["reset_at"] is None
        assert without_reset["reset_note"] == "not started"
        assert shared["paid"]["percent"] == 89
        assert shared["paid"]["reset_at"] is None
        assert shared["paid"]["reset_note"] is None
        assert separate["paid"] is None
        assert (unknown["name"], unknown["status"], unknown["reason"]) == ("codex-d", "unknown", "unreadable reply")
        clock.return_value = 309.0
        assert read().json() == answer
        assert calls == 4
        config.write_text("broken", encoding="utf-8")
        clock.return_value = 310.0
        assert read().status_code == 202
        eventually(lambda: read().status_code == 200, "failed limits refresh finishes")
        assert read().json() == answer | {"failed": True}
        assert calls == 4


def test_service_stops_during_a_limits_probe(tmp_path: Path, state: ServiceState, monkeypatch: pytest.MonkeyPatch) -> None:
    config = settings_path(tmp_path)
    config.parent.mkdir(parents=True)
    agents = [{"id": name, "tool": "codex", "configDir": str(tmp_path / name), "command": sys.executable} for name in ("codex-a", "codex-b")]
    config.write_text(json.dumps({"schemaVersion": 1, "agents": agents}), encoding="utf-8")
    entered, release = Event(), Event()
    probes: list[Thread] = []

    def probe(*_args: object, **_options: object) -> Measurement:
        probes.append(current_thread())
        entered.set()
        assert release.wait(5)
        return Measurement([LimitRow(window="7d", used="20%")], time(), {})

    monkeypatch.setattr(limits, "probe", probe)
    stop = Event()

    def serve() -> None:
        with (
            open_test_app(state, stop.set, Stores(tmp_path), None, safe=MissingSafe()) as app,
            TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as browser,
        ):
            key = browser_view_key(browser)
            assert browser.get("/dashboard/limits", headers={"Authorization": f"Bearer {key}"}).status_code == 202
            assert entered.wait(5)
            assert browser.post("/stop").status_code == 204
            assert stop.is_set()

    with ThreadPoolExecutor(max_workers=1) as service:
        stopped = service.submit(serve)
        try:
            stopped.result(timeout=2)
        finally:
            release.set()
            if probes:
                probes[0].join(timeout=5)
    assert len(probes) == 1
    assert not probes[0].is_alive()


@pytest.mark.parametrize(
    ("detail", "label", "fault"),
    [
        ("", "Connected", False),
        ("Connecting", "Connecting", False),
        ("Installing packages…", "Installing packages…", False),
        ("Waiting for the safe", "Waiting for the safe", True),
        ("The key was refused. Check Options.", "The key was refused. Check Options.", True),
        ("Install the channel skill", "Install the channel skill", True),
        ("Choose a supported mode", "Choose a supported mode", True),
        ("This channel needs a safe. This computer has no safe that Legion can use.", "This channel needs a safe. This computer has no safe that Legion can use.", True),
        ("Another program is using this channel.", "Another program is using this channel.", True),
    ],
)
def test_service_status_exposes_only_channel_connection_health(tmp_path: Path, app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch, detail: str, label: str, fault: bool) -> None:
    post: PostServices = app.state.mail
    caps = Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"}))
    binding = TEST_BINDING.model_copy(update={"kind": "lantern", "address": "fixture private address"})
    set_test_channel(post, Channel(id="lantern", name="Lantern", mode="simple", capabilities=caps, binding=binding))
    set_test_channel(post, Channel(id="quill", name="Quill", mode="simple", capabilities=caps, own_program=True))
    monkeypatch.setattr(SkillChannels, "state", lambda _, _id: detail)
    calls = 0

    def health(_: HostClient) -> Health:
        nonlocal calls
        calls += 1
        response = client.get("/status")
        assert response.is_success
        assert "fixture private" not in response.text
        return Health.model_validate_json(response.content)

    monkeypatch.setattr(HostClient, "health", health)
    report = status(Stores(tmp_path), read_service)
    assert calls == 1
    rows = {row.id: row.model_dump() for row in report.channels}
    assert rows == {
        "lantern": {"id": "lantern", "name": "Lantern", "kind": "lantern", "state": label},
        "quill": {"id": "quill", "name": "Quill", "kind": "own-program", "state": "No key"},
    }
    assert [issue.item for issue in report.issues if issue.code == "channel.connection"] == (["lantern", "quill"] if fault else ["quill"])
    assert report.channels[0].id == ("lantern" if fault else "quill")


@pytest.mark.parametrize(
    ("code", "status", "sentence"),
    [
        ("invalid", 400, "Invalid Post metadata"),
        ("missing", 404, "Letter not found"),
        ("conflict", 409, "Take the letter first"),
        ("full", 507, "Post storage is full"),
        ("unavailable", 503, "Post storage is unavailable"),
        ("unauthorized", 401, "Use the current program key"),
        ("forbidden", 403, "The Guardian session was removed."),
        ("rate", 429, "Wait before sending more messages"),
        ("backlog", 429, "Wait for existing messages to be handled"),
    ],
)
def test_post_refusal_round_trip(app: FastAPI, client: TestClient, tmp_path: Path, code: PostCode, status: int, sentence: str) -> None:
    @app.get("/post/test-refusal")
    def refuse() -> None:
        raise PostError(sentence, code=code)

    with client.stream("GET", "/post/test-refusal") as response:
        assert response.status_code == status
        with pytest.raises(PostError) as caught:
            PostClient(client, tmp_path).checked_response(response)
    assert str(caught.value) == sentence
    assert caught.value.code == code


@pytest.mark.parametrize(
    ("status", "body", "sentence"),
    [
        (403, b'{"detail":"Forbidden"}', "Post needs a verified Guardian session"),
        (400, b'{"code":"invalid","detail":"Foreign text","extra":true}', "Post is unavailable"),
        (400, b"<html>Broken answer</html>", "Post is unavailable"),
        (400, b'["Broken answer"]', "Post is unavailable"),
        (400, b'{"code":"other","detail":"Unknown code"}', "Post is unavailable"),
        (400, b'{"code":"forbidden","detail":"Wrong status"}', "Post is unavailable"),
        (400, b'{"code":"invalid","detail":"' + b"x" * 4096 + b'"}', "Post is unavailable"),
    ],
)
def test_unrecognized_post_refusal_uses_a_general_sentence(client: TestClient, tmp_path: Path, status: int, body: bytes, sentence: str) -> None:
    response = httpx.Response(status, content=body)
    with pytest.raises(PostError) as caught:
        PostClient(client, tmp_path).checked_response(response)
    assert str(caught.value) == sentence


def test_interrupted_post_refusal_preserves_send_retry_advice(tmp_path: Path, state: ServiceState) -> None:
    def body() -> Iterator[bytes]:
        yield b'{"code":"invalid",'
        raise httpx.ReadError("Connection closed while reading the body")

    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, content=body())

    folder = ServiceFolder(tmp_path)
    folder.publish(state)
    with folder.acquire(), httpx.Client(transport=httpx.MockTransport(refuse)) as http, pytest.raises(PostError) as caught:
        PostClient(http, tmp_path).send(Mailbox(guardian="keeper"), "Hello", [], "fixture-id", None)

    assert str(caught.value) == "Post did not answer. To retry, send the same letter with the same message_id."


def test_open_chat_takes_guardian_mail_with_a_repository_label(tmp_path: Path, client: TestClient) -> None:
    source = mailbox(tmp_path, "source", "sender")
    target = tmp_path / "folder-without-setup"
    target.mkdir()
    sender = proof(caller(tmp_path, source, guardian="sender"))
    recipient = caller(tmp_path, mailbox(tmp_path, "keeper-repo"), open_chat=True)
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
    assert taken.json()["envelope"]["destination"]["repository"] == str(target.resolve())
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
    (tmp_path / ".legion/service/post" / f"pack-{sent.json()['letter_id']}" / "part-0").write_bytes(b"bad")
    assert client.get(file, headers={**headers, "Range": "bytes=0-0"}).content == b"b"
    with pytest.raises(RuntimeError, match="response already started"):
        client.get(file, headers=headers)


def test_repository_mail_requires_a_completed_read_and_deleted_session_releases_it(tmp_path: Path, client: TestClient) -> None:
    repo = mailbox(tmp_path, "repo")
    first = caller(tmp_path, repo)
    second = caller(tmp_path, repo, open_chat=True)
    headers = proof(first)
    sent = client.post(LETTERS, data=pack(repo, guardian=None), files=PARTS, headers=headers)
    assert sent.status_code == 200, sent.json()
    identifier = sent.json()["letter_id"]
    letter = f"{LETTERS}/{identifier}"
    assert identifier in client.post("/post/summary", json=str(repo), headers=headers).json()
    for launch in (first, second):
        assert client.get(LETTERS, headers=proof(launch)).json() == []
        assert client.get(letter, headers=proof(launch)).status_code == 404
        assert client.post(f"{letter}/take", headers=proof(launch)).status_code == 404

    sessions = SessionStore(tmp_path)
    reads = Reads(sessions, first)
    place = find_place(repo, tmp_path)
    reads.record(place.key, "read-tag", reads.generation, repository=place.main)
    taken = client.post(f"{letter}/take", headers=headers).json()
    assert taken["envelope"]["state"] == "taken"
    reads.reset()
    assert client.get(LETTERS, headers=headers).json() == [taken["envelope"]]
    assert client.get(letter, headers=headers).json() == taken
    assert client.get(f"{letter}/files/note", headers=headers).content == PARTS["note"]
    assert client.post(f"{letter}/take", headers=headers).json() == taken
    replied = client.post(LETTERS, data=pack(repo, message_id="reply", reply_to=identifier), files=PARTS, headers=headers)
    assert replied.status_code == 200, replied.json()
    launch_path(tmp_path, first.launch_id).unlink()
    assert client.get(LETTERS, headers=headers).status_code == 403

    reads = Reads(sessions, second)
    reads.record(place.key, "read-tag", reads.generation, repository=place.main)
    assert client.get(letter, headers=proof(second)).json()["envelope"]["state"] == "taken"
    assert client.post(f"{letter}/take", headers=proof(second)).status_code == 409
    stale = client.post(f"{letter}/put-back", headers=proof(second), json={"taken_at": taken["envelope"]["taken_at"] - 1})
    assert stale.json() == taken["envelope"]
    release = client.post(f"{letter}/put-back", headers=proof(second), json={"taken_at": taken["envelope"]["taken_at"]})
    assert release.json()["state"] == "new"
    assert client.post(f"{letter}/take", headers=proof(second)).json()["envelope"]["taken_session"] == second.session_id
    sessions.delete(second.session_id)
    removed = client.get(LETTERS, headers=proof(second))
    assert removed.status_code == 403
    with pytest.raises(PostError) as caught:
        PostClient(client, tmp_path).checked_response(removed)
    assert str(caught.value) == "The Guardian session was removed."
    assert caught.value.code == "forbidden"
    resumed = caller(tmp_path, repo, session=sessions.read(first.session_id))
    reads = Reads(sessions, resumed)
    reads.record(place.key, "read-tag", reads.generation, repository=place.main)
    assert client.get(LETTERS, headers=proof(resumed)).json()[0]["state"] == "new"


def test_guardian_inbox_checks_the_session_after_receiving_the_body(tmp_path: Path, app: FastAPI, state: ServiceState, client: TestClient) -> None:
    repo = mailbox(tmp_path, "repo")
    launch = caller(tmp_path, repo)
    sent = client.post(LETTERS, data=pack(repo), files=PARTS, headers=proof(launch))
    identifier = sent.json()["letter_id"]
    query = {"action": "open", "letter_id": identifier}
    opened = client.post("/post/owner/inbox", json=query).json()
    selection = {"letter_id": identifier, "revision": opened["row"]["revision"]}
    body = json.dumps({"action": "delete", "selection": selection}).encode()

    async def request() -> httpx.Response:
        async def chunks() -> AsyncIterator[bytes]:
            yield body[:1]
            SessionStore(tmp_path).delete(launch.session_id)
            yield body[1:]

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=f"http://{state.address}") as transport:
            return await transport.post("/post/guardian/inbox", headers={"Authorization": state.authorization, **proof(launch)}, content=chunks())

    response = asyncio.run(request())
    assert response.status_code == 403
    assert client.post("/post/owner/inbox", json=query).status_code == 200


def test_rejects_calls_without_a_guardian_id_and_bad_headers_and_forged_authority(tmp_path: Path, client: TestClient) -> None:
    repo = mailbox(tmp_path, "repo")
    launch = caller(tmp_path, repo)
    headers = proof(launch)
    # A member has no Guardian call ID, even if it reaches the authenticated host door.
    assert client.get(LETTERS).status_code == 403
    assert client.get(LETTERS, headers=[(CALL_HEADER, launch.call_id)] * 2).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Authorization": "Bearer wrong"}).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Origin": ""}).status_code == 403
    assert client.get(LETTERS, headers={**headers, "Host": "localhost:9090"}).status_code == 403
    assert client.post(LETTERS, data=pack(repo, authority="owner command"), files=PARTS, headers=headers).status_code == 400
    assert client.post(LETTERS, data=pack(tmp_path / "unknown", guardian=None), files=PARTS, headers=headers).status_code == 400
    assert client.post(LETTERS, headers={**headers, "Content-Type": "multipart/form-data"}).status_code == 400


@pytest.mark.parametrize("failure", ["truncated", "disconnected", "revoked", "thread-changed"])
def test_upload_interrupted_or_caller_changed(tmp_path: Path, app: FastAPI, state: ServiceState, failure: str) -> None:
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
        elif failure == "thread-changed":
            publish_launch(tmp_path, replace(launch, thread="new-conversation-thread"))
            yield payload[start:]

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
                expected = {"revoked": 403, "truncated": 400, "thread-changed": 200}
                assert response.status_code == expected[failure], response.json()

    asyncio.run(check())
    root = tmp_path / ".legion/service/post"
    assert not list(root.glob("stage-*"))
    assert len(list(root.glob("pack-*"))) == (1 if failure == "thread-changed" else 0)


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
    status = None

    async def send(message: Message) -> None:
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]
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
    assert status == expect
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


def test_large_downloads_leave_workers_free_for_another_session(tmp_path: Path, app: FastAPI, state: ServiceState, monkeypatch: pytest.MonkeyPatch) -> None:
    measure_transfer(app, state, tmp_path, 16 * 1024**2)
    repo = tmp_path / "repo"
    owner = {"Authorization": state.authorization}
    reader = {**owner, **proof(caller(tmp_path, repo))}
    other = {**owner, **proof(caller(tmp_path, repo))}
    opened = Path.open
    release = Event()

    async def read() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def check() -> None:
        (letter,) = json.loads(await exchange(app, state, "GET", LETTERS, reader, read))
        path = f"{LETTERS}/{letter['letter_id']}/files/note"
        loop = asyncio.get_running_loop()
        reached = asyncio.Queue[None]()

        def slow_open(file: Path, *args: Any, **kwargs: Any) -> Any:
            stream = opened(file, *args, **kwargs)
            if not file.name.startswith("part-"):
                return stream

            def slow_read(size: int) -> bytes:
                loop.call_soon_threadsafe(reached.put_nowait, None)
                assert release.wait(15)
                return stream.read(size)

            return Mock(wraps=stream, read=slow_read)

        monkeypatch.setattr(Path, "open", slow_open)
        downloads = asyncio.gather(*(exchange(app, state, "GET", path, {**reader, "Range": "bytes=0-0"}, read, expect=206) for _ in range(4)))
        try:
            for _ in range(4):
                await asyncio.wait_for(reached.get(), 10)
            listed = await asyncio.wait_for(exchange(app, state, "GET", LETTERS, other, read), 5)
            assert json.loads(listed) == [letter]
        finally:
            release.set()
            assert await downloads == [b"p"] * 4

    asyncio.run(check())


@pytest.mark.parametrize("finish", [False, True])
def test_streamed_metadata_stops_at_the_budget(tmp_path: Path, app: FastAPI, state: ServiceState, finish: bool) -> None:
    repo = mailbox(tmp_path, "repo")
    headers = {"Authorization": state.authorization, **proof(caller(tmp_path, repo))}
    path = LETTERS
    if not finish:
        headers["Content-Type"] = "multipart/form-data; boundary=b"
    else:
        path += "/letter/done"

    async def body() -> AsyncIterator[bytes]:
        if not finish:
            yield b'--b\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n'
        block = b"x" * 1024**2
        for _ in range(65):
            yield block
        pytest.fail("Post kept reading after exceeding the metadata budget")

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"http://{state.address}") as door:
            response = await door.post(path, headers=headers, content=body())
            assert response.status_code == 400
            assert response.json() == {"code": "invalid", "detail": "Post metadata exceeds 64 MiB"}

    asyncio.run(check())


def test_failed_post_leaves_management_available(tmp_path: Path, state: ServiceState) -> None:
    repo = mailbox(tmp_path, "repo")
    stores = Stores(tmp_path)
    stopped = []
    with open_test_post(tmp_path, session_exists=stores.sessions.session_exists):
        pass
    root = tmp_path / ".legion/service/post"
    (root / f"pack-{'a' * 32}").mkdir()
    (root / "index.sqlite3").write_bytes(b"damaged index")
    with (
        open_test_app(state, lambda: stopped.append(True), stores, open_test_post(tmp_path, session_exists=stores.sessions.session_exists), safe=MissingSafe()) as app,
        TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as client,
    ):
        response = client.get(LETTERS, headers=proof(caller(tmp_path, repo)))
        assert response.status_code == 503
        detail = response.json()["detail"]
        assert f"Legion could not read the letter store in {root}." in detail
        assert "Install the Legion version that wrote it, or stop the service and move that folder away." in detail
        assert "Moving the folder gives up its letters." in detail
        health = client.get("/status").json()
        assert health["post_available"] is False
        assert health["post_error"] == detail
        assert client.post("/stop").status_code == 204
        assert stopped == [True]


def test_private_topic_routes_use_the_verified_guardian(tmp_path: Path, client: TestClient) -> None:
    place = mailbox(tmp_path, "source", "sender")
    launch = proof(caller(tmp_path, place, guardian="sender"))
    assert client.post("/post/filters", content="null").status_code == 403
    filters = client.post("/post/filters", content="null", headers=launch)
    assert filters.status_code == 200
    assert filters.json()["texts"] == []
    metadata = {"id": "one", "manifest": {"text": "A message"}}
    missing_version = client.post("/post/messages", files={"metadata": (None, json.dumps(metadata))}, headers=launch)
    assert missing_version.status_code == 400
    assert missing_version.json()["detail"] == "Invalid Post metadata"
    metadata["version"] = filters.json()["version"]
    form = {"metadata": (None, json.dumps(metadata))}
    assert client.post("/post/messages", files=form).status_code == 403
    first = client.post("/post/messages", files=form, headers=launch)
    assert first.status_code == 200
    assert first.json()["status"] == "nobody"
    metadata["version"] = "obsolete"
    repeat = client.post("/post/messages", files={"metadata": (None, json.dumps(metadata))}, headers=launch)
    assert repeat.json() == first.json()


def test_waiting_can_list_only_new_or_taken_by_this_session(tmp_path: Path, client: TestClient) -> None:
    repo = mailbox(tmp_path, "repo")
    first = caller(tmp_path, repo)
    second = caller(tmp_path, repo, open_chat=True)
    headers = proof(first)
    one = client.post(LETTERS, data=pack(repo, message_id="one"), files=PARTS, headers=headers).json()["letter_id"]
    two = client.post(LETTERS, data=pack(repo, message_id="two"), files=PARTS, headers=headers).json()["letter_id"]
    assert client.post(f"{LETTERS}/{one}/take", headers=headers).status_code == 200
    for launch, action, expected in (
        (first, "waiting", two),
        (first, "taken", one),
        (second, "others", one),
    ):
        response = client.get(LETTERS, params={"view": action}, headers=proof(launch))
        assert response.status_code == 200
        assert [item["letter_id"] for item in response.json()] == [expected]


def test_notices_fan_out_and_replies_prefer_original_session(tmp_path: Path, client: TestClient, notices: list[GuardianLaunch]) -> None:
    src = mailbox(tmp_path, "source", "sender")
    dst = mailbox(tmp_path, "target")
    source = caller(tmp_path, src, guardian="sender")
    peer = caller(tmp_path, src, guardian="sender")
    first = caller(tmp_path, dst)
    second = caller(tmp_path, dst)
    third = caller(tmp_path, src)

    def post(launch: GuardianLaunch, data: dict[str, str]) -> str:
        result = client.post(LETTERS, data=data, files=PARTS, headers=proof(launch))
        assert result.status_code == 200
        return result.json()["letter_id"]

    letter = post(source, pack(dst))
    eventually(lambda: len(notices) == 3, "all three destination sessions to be woken")
    assert {item.session_id for item in notices} == {first.session_id, second.session_id, third.session_id}
    notices.clear()
    assert post(source, pack(dst)) == letter
    assert notices == []
    assert client.post(f"{LETTERS}/{letter}/take", headers=proof(first)).status_code == 200
    post(first, pack(src, guardian="sender", message_id="reply", reply_to=letter))
    eventually(lambda: notices, "the target session to be woken")
    assert [item.session_id for item in notices] == [source.session_id]
    assert "answer to your letter" in client.post("/post/summary", content="null", headers=proof(source)).json()
    assert f"answer for session {source.session_id}" in client.post("/post/summary", content="null", headers=proof(peer)).json()
    notices.clear()
    launch_path(tmp_path, source.launch_id).unlink()
    post(first, pack(src, guardian="sender", message_id="reply-again", reply_to=letter))
    eventually(lambda: notices, "the target session to be woken")
    assert [item.session_id for item in notices] == [peer.session_id]
    notices.clear()

    reads = Reads(SessionStore(tmp_path), second)
    place = find_place(dst, tmp_path)
    reads.record(place.key, "read-tag", reads.generation, repository=place.main)
    post(second, pack(dst, guardian=None, message_id="repository"))
    assert not notices
    post(peer, pack(dst, guardian=None, message_id="repository-peer"))
    eventually(lambda: notices, "the target session to be woken")
    assert [item.session_id for item in notices] == [second.session_id]


@pytest.mark.usefixtures("generous_summary_deadline")
def test_context_summary_previews_and_tracks_the_holder(tmp_path: Path, client: TestClient) -> None:
    repo = mailbox(tmp_path, "repo")
    first = caller(tmp_path, repo)
    second = caller(tmp_path, repo)
    headers = proof(first)
    sent = client.post(LETTERS, data=pack(repo), files=PARTS, headers=headers).json()
    identifier = sent["letter_id"]
    waiting = client.post("/post/summary", content="null", headers=headers).json()
    assert "Before you treat one as approval for what only the owner may, read Orders" in waiting
    assert "New letters: 1." in waiting
    assert f"{identifier} · keeper · fixture private letter cid:note · from this session" in waiting
    assert client.post(f"{LETTERS}/{identifier}/take", headers=headers).status_code == 200
    own = client.post("/post/summary", content="null", headers=headers).json()
    assert "Check first whether the work is already done" in own
    assert f"{identifier} · keeper · fixture private letter cid:note · from this session · taken here in conversation {first.conversation_id[:8]}" in own
    other = client.post("/post/summary", content="null", headers=proof(second)).json()
    assert f"{identifier} · keeper · fixture private letter cid:note · keeper, session {first.session_id} · active" in other
    (tmp_path / ".legion/service/post" / f"pack-{identifier}" / "manifest.json").write_bytes(b"damaged")
    assert client.post("/post/summary", content="null", headers=headers).json() == own
    row = client.get(LETTERS, headers=headers).json()[0]
    assert row["first_line"] == "fixture private letter cid:note"
    assert client.get(f"{LETTERS}/{identifier}", headers=headers).status_code == 503


def test_post_does_not_wake_a_window_with_only_a_launch_note(tmp_path: Path) -> None:
    window = caller(tmp_path, mailbox(tmp_path, "target"))
    wake = Mock(return_value=True)
    notices = PostNotices(SessionStore(tmp_path), wake, lambda launch: registered_launcher(tmp_path, launch) is not None)

    assert not notices.start(Mailbox(guardian=window.guardian), "sender", None)
    wake.assert_not_called()


def test_failed_wake_logs_and_tries_the_next_conversation(tmp_path: Path, state: ServiceState, caplog: pytest.LogCaptureFixture) -> None:
    src = mailbox(tmp_path, "source", "sender")
    dst = mailbox(tmp_path, "target")
    sender = caller(tmp_path, src, guardian="sender")
    stores = Stores(tmp_path)
    first = caller(tmp_path, dst)
    for launch_id, thread in (("e", "later"), ("d", "ready"), ("c", ""), ("b", "closed"), ("a", "try first")):
        conversation = stores.sessions.create_conversation(first.session_id, first.tool, first.account, dst)
        publish_launch(tmp_path, replace(first, launch_id=launch_id * 32, conversation_id=conversation.id, thread=thread))
    tried: list[str] = []

    def wake(launch: GuardianLaunch, _pointer: str, _home: Path, warn: Callable[[str], None]) -> bool:
        tried.append(launch.thread)
        if launch.thread == "try first":
            raise ValueError("failed at the wake boundary")
        if launch.thread == "ready":
            warn("message saved; wake failed.")
        return launch.thread == "later"

    with (
        open_test_app(
            state,
            lambda: None,
            stores,
            open_test_post(tmp_path, session_exists=stores.sessions.session_exists),
            notices=PostNotices(stores.sessions, wake, lambda window: window.thread != "closed"),
            safe=MissingSafe(),
        ) as app,
        TestClient(app, base_url=f"http://{state.address}", headers={"Authorization": state.authorization}) as door,
    ):
        assert door.post(LETTERS, data=pack(dst), files=PARTS, headers=proof(sender)).status_code == 200
        eventually(lambda: len(tried) >= 3 and tried[-1] == "later", "the last wake attempt")
        assert tried == ["try first", "", "ready", "later"]
        assert caplog.messages.count("Letter saved; wake failed.") == 1
        assert caplog.messages.count("message saved; wake failed.") == 1


@pytest.mark.usefixtures("generous_summary_deadline")
def test_owner_inbox_shows_a_deleted_recipient(tmp_path: Path, client: TestClient) -> None:
    source = mailbox(tmp_path, "source", "sender")
    target = mailbox(tmp_path, "target")
    launch = caller(tmp_path, source, guardian="sender")
    assert launch.call_id
    headers = {CALL_HEADER: launch.call_id}
    sent = client.post(LETTERS, data=pack(target), files=PARTS, headers=headers)
    assert sent.status_code == 200
    letter_id = sent.json()["letter_id"]
    GuardianStore(tmp_path).guardian_profile("keeper").unlink()
    response = client.post("/post/owner/inbox", json={"action": "list"})
    assert response.status_code == 200
    assert response.json()["letters"][0]["reason"] == "keeper is deleted"
    assert response.json()["letters"][0]["attention"] == {"kind": "deleted", "detail": "keeper"}
    assert response.json()["letters"][0]["letter_id"] == letter_id
    assert f"1 letter in the Inbox needs you. IDs: {letter_id}" in client.post("/post/summary", content="null", headers=headers).json()
    assert client.post("/post/owner/inbox", json={"action": "list"}, headers=headers).status_code == 403


def test_owner_inbox_discards_waiting_messages(tmp_path: Path, client: TestClient, app: FastAPI) -> None:
    repo = mailbox(tmp_path, "repo")
    headers = proof(caller(tmp_path, repo))
    post: PostServices = app.state.mail
    caps = Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=frozenset({"topics"}))
    set_test_channel(post, Channel(id="chat", name="Example", mode="topics", place="paired", writer="owner", capabilities=caps))
    set_test_topic(post, "chat", Topic(id="room", name="Room", purpose="talk", guardians=frozenset({"keeper"})))
    [command] = post.queue.ready("chat")
    owner_route = "/post/owner/inbox"
    assert client.post(owner_route, json={"action": "list"}).json()["outgoing_count"] == 0
    post.delivery.record("chat", command.id, Result(status="done", topic_id="remote-room"))
    post.queue.send_test("chat", "room", "topics")
    [message] = post.queue.ready("chat")
    post.delivery.manifest("chat", message.id)
    set_test_topic(post, "chat", Topic(id="other", name="Other Room", purpose="talk", guardians=frozenset({"keeper"})))
    [pending_command] = [entry for entry in post.queue.pending("chat") if entry.kind == "command"]
    listed = client.post(owner_route, json={"action": "list"}).json()
    assert listed["outgoing_count"] == 1
    discard = {"action": "delete_outgoing", "read_at": listed["read_at"]}
    refused = client.post("/post/guardian/inbox", json=discard, headers=headers)
    assert refused.status_code >= 400
    assert post.queue.pending("chat")
    assert client.post(owner_route, json=discard).json()["changed"]
    assert client.post(owner_route, json={"action": "list"}).json()["outgoing_count"] == 0
    assert [entry.id for entry in post.queue.pending("chat")] == [pending_command.id]
    [discarded] = [entry for entry in post.history.settled("chat") if entry.id == message.id]
    assert discarded.result is not None
    assert discarded.result.status == "unconfirmed"
    with pytest.raises(PostError, match="Only a failed message or change can be sent again"):
        post.history.resend("chat", message.id)


def test_guardian_inbox_can_open_finished_mail_and_cannot_delete_it_in_bulk(tmp_path: Path, client: TestClient) -> None:
    source = mailbox(tmp_path, "source", "sender")
    target = mailbox(tmp_path, "target")
    sender = proof(caller(tmp_path, source, guardian="sender"))
    keeper = proof(caller(tmp_path, target))
    sent = client.post(LETTERS, data=pack(target), files=PARTS, headers=sender)
    letter_id = sent.json()["letter_id"]
    assert client.post(f"{LETTERS}/{letter_id}/take", headers=keeper).is_success
    before = client.post("/post/owner/inbox", json={"action": "open", "letter_id": letter_id}).json()["row"]
    assert client.post(f"{LETTERS}/{letter_id}/done", json={"note": "Read"}, headers=keeper).is_success

    route = "/post/guardian/inbox"
    assert client.post(route, json={"action": "finished"}).status_code == 403
    rows = client.post(route, json={"action": "finished", "guardian": "keeper"}, headers=sender).json()["letters"]
    assert len(rows) == 1
    row = rows[0]
    assert row["note"] == "Read"
    assert row["letter_id"] == letter_id
    assert "message_id" not in row
    assert "taken_session" not in row
    assert client.post(route, json={"action": "delete_finished", "oldest": 0, "read_at": datetime.now(UTC).timestamp()}, headers=sender).status_code == 400

    stale = {"letter_id": letter_id, "revision": before["revision"]}
    changed = client.post(route, json={"action": "put_back", "selection": stale}, headers=sender).json()
    assert changed == {"changed": False, "current": row, "reason": None}

    details = client.post(route, json={"action": "open", "letter_id": letter_id}, headers=sender).json()
    assert details["manifest"]["parts"][0]["display_name"] == "note.bin"
    file = client.post("/post/owner/inbox", json={"action": "file", "letter_id": letter_id, "part_id": "note"})
    assert file.content == PARTS["note"]
    select = {"letter_id": letter_id, "revision": row["revision"]}
    assert client.post(route, json={"action": "delete", "selection": select}, headers=sender).json()["changed"]


@pytest.mark.usefixtures("generous_summary_deadline")
def test_context_bounds_inbox_ids_and_keeps_the_guardians_mail(tmp_path: Path, client: TestClient, app: FastAPI) -> None:
    home = mailbox(tmp_path, "repo")
    launch = caller(tmp_path, home)
    post: PostServices = app.state.mail
    sender = Reader("sender", "send-session", "send-chat")
    ids = []
    for number in range(8):
        guardian = "keeper" if number == 0 else "gone"
        with post.letters.upload(sender, Mailbox(guardian=guardian), str(number), Manifest(text=f"Fixture {number}")) as saved:
            pass
        assert saved.letter_id
        ids.append(saved.letter_id)
    summary = client.post("/post/summary", headers=proof(launch), content="null").json()
    assert "7 letters in the Inbox need you." in summary
    assert "2 more" in summary
    assert summary.splitlines()[0].endswith(", ".join(reversed(ids[3:])) + " · 2 more")
    assert ids[0] in summary
    assert "Fixture 0" in summary
    assert ids[1] not in summary
    assert ids[2] not in summary


def test_slow_attention_check_does_not_hide_own_mail(tmp_path: Path, client: TestClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    post: PostServices = app.state.mail
    sender = Reader("sender", "send-session", "send-chat")
    with post.letters.upload(sender, Mailbox(guardian="keeper"), "own", Manifest(text="One new letter")):
        pass
    with post.letters.upload(sender, Mailbox(guardian="gone"), "other", Manifest(text="Needs attention")):
        pass
    release = Event()
    profile = GuardianStore.guardian_profile

    def slow(guardians: GuardianStore, guardian: str) -> Path:
        if guardian == "gone":
            release.wait()
        return profile(guardians, guardian)

    monkeypatch.setattr(GuardianStore, "guardian_profile", slow)
    try:
        summary = client.post("/post/summary", headers=proof(launch), content="null").json()
        assert "One new letter" in summary
        assert "Inbox needs" not in summary
    finally:
        release.set()


def test_slow_topic_lines_are_left_out_after_a_quarter_of_a_second(tmp_path: Path, client: TestClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "repo"))
    post: PostServices = app.state.mail
    with post.letters.upload(Reader("sender", "send-session", "send-chat"), Mailbox(guardian="keeper"), "own", Manifest(text="One new letter")):
        pass
    set_test_channel(post, Channel(id="chat", name="Example", mode="topics", place="paired", writer="owner", capabilities=Capabilities(outgoing=frozenset({"text"}), modes=frozenset({"topics"}))))
    set_test_topic(post, "chat", Topic(id="news", name="News", purpose="follow", guardians=frozenset({"keeper"})))

    def slow(_guardian: str) -> bool:
        Event().wait(0.35)  # wait-ok: longer than the topic lines may take
        return True

    monkeypatch.setattr(post.topics, "guardian_exists", slow)
    summary = client.post("/post/summary", headers=proof(launch), content="null").json()

    assert "One new letter" in summary
    assert TOPICS_LATE in summary


def test_owner_put_back_wakes_the_recipient_and_give_explains_same_guardian(
    tmp_path: Path,
    client: TestClient,
    notices: list[GuardianLaunch],
) -> None:
    repo = mailbox(tmp_path, "repo")
    receiver = caller(tmp_path, repo)
    sender = caller(tmp_path, mailbox(tmp_path, "source", "sender"), guardian="sender")
    letter_id = client.post(LETTERS, headers=proof(sender), data=pack(repo), files=PARTS).json()["letter_id"]
    eventually(lambda: notices == [receiver], "first wake")
    client.post(f"{LETTERS}/{letter_id}/take", headers=proof(receiver)).raise_for_status()
    route = "/post/owner/inbox"
    row = client.post(route, json={"action": "open", "letter_id": letter_id}).json()["row"]
    selection = {"letter_id": letter_id, "revision": row["revision"]}
    same = client.post(route, json={"action": "give", "guardian": "keeper", "selection": selection}).json()
    assert same == {"changed": False, "current": row, "reason": "This Guardian already has the letter."}
    assert client.post(route, json={"action": "put_back", "selection": selection}).json()["changed"]
    eventually(lambda: notices == [receiver, receiver], "wake after putting the letter back")


def test_putting_back_a_dashboard_answer_wakes_the_asking_session(tmp_path: Path, client: TestClient, app: FastAPI, notices: list[GuardianLaunch]) -> None:
    repo = mailbox(tmp_path, "shop", guardian="river")
    asking = caller(tmp_path, repo, guardian="river")
    caller(tmp_path, repo, guardian="river")
    post: PostServices = app.state.mail
    post.owner_answers.send(question(asking.session_id), "Done")
    [letter] = post.letters.waiting(Reader("river", asking.session_id, asking.conversation_id))
    eventually(lambda: notices == [asking], "wake for the answer")
    client.post(f"{LETTERS}/{letter.letter_id}/take", headers=proof(asking)).raise_for_status()
    route = "/post/owner/inbox"
    row = client.post(route, json={"action": "open", "letter_id": letter.letter_id}).json()["row"]
    selection = {"letter_id": letter.letter_id, "revision": row["revision"]}
    assert client.post(route, json={"action": "put_back", "selection": selection}).json()["changed"]
    eventually(lambda: notices == [asking, asking], "wake after putting back the answer")


def test_topic_letters_show_sender_and_wake_the_session_that_asked(
    tmp_path: Path,
    client: TestClient,
    app: FastAPI,
    notices: list[GuardianLaunch],
) -> None:
    repo = mailbox(tmp_path, "repo")
    launch = caller(tmp_path, repo)
    caller(tmp_path, repo)
    post: PostServices = app.state.mail
    set_test_channel(
        post,
        Channel(
            id="phone",
            name="Phone",
            binding=TEST_BINDING,
            mode="simple",
            writer="owner",
            capabilities=Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=frozenset({"simple"})),
        ),
    )
    set_test_topic(post, "phone", Topic(name="Talk", purpose="talk", guardians=frozenset({"keeper"})))
    filters = client.post("/post/filters", headers=proof(launch), content="null").json()
    metadata = {"id": "question", "version": filters["version"], "manifest": {"text": "Question"}}
    sent = client.post("/post/messages", headers=proof(launch), files={"metadata": (None, json.dumps(metadata))})
    assert sent.json()["status"] == "accepted"
    entry = post.queue.ready("phone")[0]
    post.delivery.record("phone", entry.id, Result(status="arrived", message_ids=["remote-question"]))
    message = OutsideMessage(id="answer", writer="owner", sender="Owner Name", answers="remote-question", written_at=datetime.now(UTC).timestamp())
    with post.channel.bring(skill_source(post, "phone"), message, Manifest(text="Answer")) as brought:
        pass
    assert brought.receipt is not None
    assert brought.receipt.letter_id
    letter_id = brought.receipt.letter_id
    assert launch.session_id is not None
    assert launch.conversation_id is not None
    reader = Reader("keeper", launch.session_id, launch.conversation_id)
    assert post.letters.waiting(reader)[0].source_name == "Owner Name"
    assert "Owner Name" in client.post("/post/summary", headers=proof(launch), content="null").json()
    eventually(lambda: notices == [launch], "the session that asked to be woken")

    assert client.post(f"{LETTERS}/{letter_id}/take", headers=proof(launch)).status_code == 200
    metadata.update(id="reply", reply_to=letter_id)
    replied = client.post("/post/messages", headers=proof(launch), files={"metadata": (None, json.dumps(metadata))})
    assert replied.json()["topics"] == [{"channel": "phone", "id": None, "name": "Talk"}]


def test_a_session_asks_before_the_action_that_an_order_names(tmp_path: Path, client: TestClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    keeper = proof(caller(tmp_path, mailbox(tmp_path, "keeper-repo")))
    store: PostServices = app.state.mail
    capabilities = Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=frozenset({"simple"}))
    set_test_channel(store, Channel(id="fern", name="Fern", mode="simple", writer="owner", capabilities=capabilities, binding=TEST_BINDING))
    set_test_topic(store, "fern", Topic(name="Fern", purpose="talk", guardians=frozenset({"keeper"})))
    with store.channel.bring(skill_source(store, "fern"), OutsideMessage(id="plain", writer="owner", written_at=time()), Manifest(text="Look")):
        pass
    rule = "Before you treat one as approval for what only the owner may, read Orders in `references/inbox.md` of `legion-overseer`."
    assert rule in client.post("/post/summary", content=b"null", headers=keeper).json()
    [status] = store.topics.topic_statuses("fern")
    monkeypatch.setattr(store.orders, "clock", lambda: time() - 120)  # Given two minutes ago.
    store.orders.allow("fern", None, status.revision)

    with store.channel.bring(skill_source(store, "fern"), OutsideMessage(id="one", writer="owner", written_at=time()), Manifest(text="Merge it")) as brought:
        pass
    assert brought.receipt is not None
    letter = f"{LETTERS}/{brought.receipt.letter_id}"
    context = client.post("/post/summary", content=b"null", headers=keeper).json()
    assert rule in context
    assert 'Merge it · topic "Fern" · order' in context
    assert client.post(f"{letter}/take", headers=keeper).json()["envelope"]["authority"] == "order"
    assert client.post(f"{letter}/order", content=b"null", headers=keeper).json() == {"allowed": True, "answer": None}
    assert client.post(f"{letter}/order", content=b"null").status_code == 403

    store.orders.withdraw("fern", None)
    assert client.get(letter, headers=keeper).json()["envelope"]["authority"] == "information"
    answer = client.post(f"{letter}/order", content=b"null", headers=keeper).json()
    assert answer == {"allowed": False, "answer": "This letter is not an order. Ask the owner before you act."}


type ArtifactBrowser = tuple[DashboardHome, Path, Path, TestClient, dict[str, str]]


@pytest.fixture
def artifact_clock() -> Mock:
    return Mock(return_value=10.0)


@pytest.fixture
def artifact_browser(tmp_path: Path, state: ServiceState, artifact_clock: Mock) -> Iterator[ArtifactBrowser]:
    place = DashboardHome(tmp_path)
    project = place.project("shop")
    folder = artifact(project)
    with (
        open_test_app(state, lambda: None, place.stores, None, safe=MissingSafe(), clock=artifact_clock) as app,
        TestClient(app, base_url=f"http://{state.address}") as browser,
    ):
        view = {"Authorization": f"Bearer {browser_view_key(browser, {'Authorization': state.authorization})}"}
        yield place, project, folder, browser, view


def artifact_reply(fixture: ArtifactBrowser, name: str) -> httpx.Response:
    _, shop, _, browser, view = fixture
    return browser.get("/dashboard/file", params={"place": f"{repo_key(shop)}/artifacts/{PACK}/{name}"}, headers=view)


def test_dashboard_downloads_binary_as_an_attachment(artifact_browser: ArtifactBrowser, monkeypatch: pytest.MonkeyPatch) -> None:
    _, shop, folder, browser, view = artifact_browser
    content = b"%PDF-1.7\0binary"
    (folder / "shop.pdf").write_bytes(content)
    assert artifact_reply(artifact_browser, "shop.pdf").status_code == 415
    params = {"place": f"{repo_key(shop)}/artifacts/{PACK}/shop.pdf", "download": "true"}
    reply = browser.get("/dashboard/file", params=params, headers=view)
    assert reply.status_code == 200
    assert reply.content == content
    assert reply.headers["content-type"] == "application/octet-stream"
    assert reply.headers["content-disposition"] == "attachment; filename*=UTF-8''shop.pdf"
    monkeypatch.setattr(_file_kinds, "FILE_LIMIT", len(content) - 1)
    refused = browser.get("/dashboard/file", params=params, headers=view)
    assert refused.status_code == 413
    assert refused.json()["detail"] == "This file is too large to download here. Get it from the artifact's folder on the Legion computer."


def test_media_comes_with_its_fixed_type(artifact_browser: ArtifactBrowser) -> None:
    _, _, folder, _, _ = artifact_browser
    for names, mime in (
        ("png", "image/png"),
        ("jpg jpeg", "image/jpeg"),
        ("gif", "image/gif"),
        ("webp", "image/webp"),
        ("ogg oga opus", "audio/ogg"),
        ("mp3", "audio/mpeg"),
        ("wav", "audio/wav"),
        ("m4a", "audio/mp4"),
        ("flac", "audio/flac"),
        ("mp4", "video/mp4"),
        ("webm", "video/webm"),
        ("ogv", "video/ogg"),
        ("mov", "video/quicktime"),
    ):
        for ending in names.split():
            name = "sample." + ending.upper()
            content = b"<p>False ending</p>"
            (folder / name).write_bytes(content)
            response = artifact_reply(artifact_browser, name)
            assert response.content == content
            assert response.headers["content-type"] == mime
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["cache-control"] == "no-store"


def test_a_box_address_works_once_and_expires(artifact_browser: ArtifactBrowser, artifact_clock: Mock) -> None:
    _, _, folder, browser, view = artifact_browser
    (folder / "sample.htm").write_text("<p>Fixture</p>", encoding="utf-8")
    route = "/dashboard/box"

    def fresh() -> str:
        answer = artifact_reply(artifact_browser, "sample.htm").json()
        assert set(answer) == {"box"}
        return answer["box"]

    page = fresh()
    gone = b"Open the file again."
    wrong = (({"page": "dt-short"}, gone), ({"page": "dt-" + "0" * 64}, gone))
    for params, said in wrong:
        refused = browser.get(route, params=params)
        assert (refused.status_code, refused.content, refused.headers["cache-control"]) == (403, said, "no-store")
    for params in ({}, {"page": page, "extra": "one"}):
        response = browser.get(route, params=params)
        assert (response.status_code, response.json()["code"], response.headers["cache-control"]) == (400, "invalid", "no-store")
    for headers in ({"Origin": "null"}, {"Host": "elsewhere.invalid"}, view):
        assert browser.get(route, params={"page": page}, headers=headers).status_code == 403
    with ThreadPoolExecutor(max_workers=2) as worker:
        first, second = sorted(worker.map(lambda _: browser.get(route, params={"page": page}), range(2)), key=lambda response: response.status_code)
    assert first.status_code == 200
    assert first.text.startswith("<p>Fixture</p>")
    assert (second.status_code, second.content) == (403, gone)
    expired = fresh()
    artifact_clock.return_value = 40.0
    assert browser.get(route, params={"page": expired}).content == gone
    addresses = [fresh() for _ in range(9)]
    assert browser.get(route, params={"page": addresses[0]}).status_code == 403
    assert browser.get(route, params={"page": addresses[1]}).status_code == 200


def test_outside_box_is_single_use_and_follows_its_token(artifact_browser: ArtifactBrowser, artifact_clock: Mock) -> None:
    place, shop, folder, browser, _ = artifact_browser
    tokens = TokenStore(place.stores.home)
    issued = tokens.create("Tablet", "read")
    (folder / "sample.htm").write_text("<p>Fixture</p>", encoding="utf-8")
    outside = {"Host": OUTSIDE}

    def ticket() -> dict[str, str]:
        reply = browser.get("/dashboard/file", params={"place": f"{repo_key(shop)}/artifacts/{PACK}/sample.htm"}, headers=outside | {"Authorization": f"Bearer {issued.text}"})
        return {"page": reply.json()["box"]}

    page = ticket()
    assert browser.get("/dashboard/box", params=page).status_code == 403
    assert browser.get("/dashboard/box", params=page, headers={"Host": "elsewhere.invalid"}).text.startswith("<p>Fixture</p>")
    used = browser.get("/dashboard/box", params=page, headers=outside)
    assert (used.status_code, used.text, used.headers["content-type"]) == (403, "Open the file again.", "text/html; charset=utf-8")
    page = ticket()
    artifact_clock.return_value += 31
    assert browser.get("/dashboard/box", params=page, headers=outside).text == "Open the file again."
    page = ticket()
    tokens.change(tokens.list()[0])
    refused = browser.get("/dashboard/box", params=page, headers=outside)
    assert (refused.status_code, refused.text) == (403, "Open the file again.")


def test_the_box_and_page_policies_are_exact(artifact_browser: ArtifactBrowser, state: ServiceState) -> None:
    _, _, folder, browser, _ = artifact_browser
    shell = browser.get("/dashboard")
    nonce = shell.text.split('<script nonce="', 1)[1].split('"', 1)[0]
    assert shell.headers["content-security-policy"] == (
        f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; connect-src 'self'; "
        f"base-uri 'none'; frame-ancestors 'none'; form-action 'none'; img-src data: blob: http://{state.address}/dashboard/box; media-src blob:; "
        f"frame-src http://{state.address}/dashboard/box"
    )
    assert shell.headers["referrer-policy"] == "no-referrer"
    html = "<!doctype html><script>document.title = 'Café'</script>\r\n"
    (folder / "sample.html").write_bytes(html.encode())
    box = browser.get("/dashboard/box", params={"page": artifact_reply(artifact_browser, "sample.html").json()["box"]})
    assert box.content.startswith(html.encode())
    assert 'parent.postMessage("legion:leave-large-view", "*")' in box.text[len(html) :]
    assert box.headers["connection-allowlist"] == "()"
    assert box.headers["content-security-policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src data:; font-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; "
        "script-src 'unsafe-inline'; sandbox allow-scripts"
    )
    assert box.headers["referrer-policy"] == "no-referrer"
    assert box.headers["x-dns-prefetch-control"] == "off"
    assert box.headers["x-content-type-options"] == "nosniff"
    assert box.headers["cache-control"] == "no-store"
    assert box.headers["content-type"] == "text/html; charset=utf-8"


def test_mermaid_preview_uses_a_one_use_script_only_box(artifact_browser: ArtifactBrowser) -> None:
    _, _, folder, browser, view = artifact_browser
    source = "flowchart LR\nA --> B\n"
    for name, text in {"diagram.md": f"```mermaid\n{source}```\n", "diagram.mmd": source, "diagram.mermaid": source}.items():
        (folder / name).write_bytes(text.encode("utf-8"))
        assert artifact_reply(artifact_browser, name).json() == {"parts": [["pre", "mermaid", ["code", None, source]]]}
    own = view | {"Origin": str(browser.base_url).rstrip("/")}
    assert browser.post("/dashboard/diagram").status_code == 403
    assert browser.post("/dashboard/diagram", headers=view).status_code == 403
    assert browser.get("/dashboard/diagram", headers=view).status_code == 405
    ticket = browser.post("/dashboard/diagram", headers=own).json()["box"]
    box = browser.get("/dashboard/box", params={"page": ticket})
    nonce = box.text.split('<script nonce="', 1)[1].split('"', 1)[0]
    assert box.headers["content-security-policy"] == (
        f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox allow-scripts"
    )
    assert box.headers["connection-allowlist"] == "()"
    assert box.headers["referrer-policy"] == "no-referrer"
    assert browser.get("/dashboard/box", params={"page": ticket}).status_code == 403


@pytest.mark.parametrize("encoding", ["utf-8-sig", "utf-16", "utf-16-be", "utf-32", "utf-32-be"])
def test_html_box_decodes_marked_text_as_utf8(artifact_browser: ArtifactBrowser, encoding: str) -> None:
    _, _, folder, browser, _ = artifact_browser
    html = "<p>Café</p>\r\n"
    text = "\ufeff" + html if encoding.endswith("-be") else html
    (folder / "sample.htm").write_bytes(text.encode(encoding))
    box = browser.get("/dashboard/box", params={"page": artifact_reply(artifact_browser, "sample.htm").json()["box"]})
    assert box.content.startswith(html.encode("utf-8"))


def test_an_unreadable_html_file_returns_a_problem_instead_of_a_box(artifact_browser: ArtifactBrowser) -> None:
    _, _, folder, _, _ = artifact_browser
    (folder / "sample.html").write_bytes(b"<p>\xff</p>")
    response = artifact_reply(artifact_browser, "sample.html")
    assert (response.status_code, response.json()) == (415, {"code": "not_text", "detail": "This file is not readable text."})


def test_svg_is_only_a_picture_in_our_page(artifact_browser: ArtifactBrowser) -> None:
    _, _, folder, browser, _ = artifact_browser
    (folder / "image.svg").write_bytes(b"<svg/>")
    answer = artifact_reply(artifact_browser, "image.svg").json()
    box = browser.get("/dashboard/box", params={"page": answer["box"]})
    assert box.content == b"<svg/>"
    assert "connection-allowlist" not in box.headers
    assert box.headers["content-type"] == "image/svg+xml"
    assert box.headers["content-security-policy"] == (
        "default-src 'none'; style-src 'unsafe-inline'; img-src data:; media-src data:; font-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox"
    )
    assert browser.get("/dashboard/box", params={"page": answer["box"]}).status_code == 403


def test_large_files_are_refused_before_they_are_read(artifact_browser: ArtifactBrowser, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, folder, _, _ = artifact_browser
    opened = _packs.open_regular
    read = Mock(side_effect=AssertionError("An oversized file was read"))

    @contextmanager
    def large(path: Path, **options: Any) -> Iterator[tuple[Any, int]]:
        with opened(path, **options) as original:
            limit = {"oversized.mp4": 100 * 1024**2, "oversized.html": 5 * 1024**2, "oversized.svg": 5 * 1024**2}.get(path.name)
            yield (Mock(read=read), limit + 1) if limit is not None else original

    monkeypatch.setattr(_packs, "open_regular", large)
    for name in ("oversized.mp4", "oversized.html", "oversized.svg"):
        (folder / name).touch()
        response = artifact_reply(artifact_browser, name)
        assert (response.status_code, response.json()) == (413, {"code": "too_large", "detail": "This file is too large to show here."})
    read.assert_not_called()


def test_a_media_read_leaves_the_dashboard_worker_free(artifact_browser: ArtifactBrowser, monkeypatch: pytest.MonkeyPatch) -> None:
    _, shop, folder, browser, view = artifact_browser
    name = "sample.mp4"
    (folder / name).write_bytes(b"fixture")
    entered, release = Event(), Event()
    opened = _packs.open_regular

    @contextmanager
    def pause(path: Path, **options: Any) -> Iterator[tuple[Any, int]]:
        with opened(path, **options) as (source, size):

            def read(amount: int) -> bytes:
                entered.set()
                assert release.wait(10), "The dashboard read did not finish"
                return source.read(amount)

            yield (Mock(read=read), size) if path.name == name else (source, size)

    monkeypatch.setattr(_packs, "open_regular", pause)
    with ThreadPoolExecutor(max_workers=2) as worker:
        media = worker.submit(artifact_reply, artifact_browser, name)
        try:
            eventually(entered.is_set, "the media read started", timeout=5)
            page = worker.submit(browser.get, "/dashboard/view", params={"place": f"{repo_key(shop)}/artifacts"}, headers=view)
            assert page.result(timeout=5).status_code == 200
            assert not media.done()
        finally:
            release.set()
        assert media.result(timeout=5).content == b"fixture"


def test_the_file_route_needs_the_view_key_and_a_listed_file(artifact_browser: ArtifactBrowser) -> None:
    place, shop, folder, browser, view = artifact_browser
    route = "/dashboard/file"
    (folder / "note.txt").write_bytes(b"A note.")
    address = f"{repo_key(shop)}/artifacts"
    listed = f"{address}/{PACK}/note.txt"
    assert browser.get(route, params={"place": listed}).status_code == 403
    assert browser.get(route, params={"place": listed}, headers=view | {"Origin": str(browser.base_url)}).status_code == 403
    response = browser.get(route, params={"place": listed}, headers=view)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    (folder / ARTIFACT_NAME).write_bytes(b"# Opened fixture")
    formatted = browser.get(route, params={"place": f"{address}/{PACK}/{ARTIFACT_NAME}"}, headers=view)
    assert formatted.json() == {"parts": [["h4", None, "Opened fixture"]]}
    other_id = "20260502-100200-a002"
    other = artifact(place.project("other"), identifier=other_id)
    (other / "note.txt").write_bytes(b"Other project")
    unsealed = place.root / "unsealed"
    unsealed.mkdir()
    place.run("form", "river", unsealed, "Build form")
    for value in (
        f"{address}/{PACK}/../note.txt",
        f"{address}/{other_id}/note.txt",
        f"{address}/wrong/note.txt",
        f"{address}/{PACK}/NOTE.txt",
        f"{repo_key(unsealed)}/artifacts/{PACK}/note.txt",
    ):
        assert browser.get(route, params={"place": value}, headers=view).status_code == 404
    make_link(folder / "link", other)
    assert browser.get(route, params={"place": f"{address}/{PACK}/link"}, headers=view).status_code == 404
    for params in ([], [("place", listed), ("extra", "one")]):
        response = browser.get(route, params=params, headers=view)
        assert (response.status_code, response.json()["code"]) == (400, "invalid")


def test_an_unknown_or_deleted_guardian_address_is_not_found(artifact_browser: ArtifactBrowser) -> None:
    place, _, _, browser, view = artifact_browser
    place.guardian("River")
    place.chat("river", "Sample work")
    guardian = place.home / ".legion/guardians/river"
    pack = guardian / "docs" / PACK
    write_json(pack / "index.json", {"title": "Evidence"})
    (pack / ARTIFACT_NAME).write_bytes(b"# Opened fixture")
    address = "guardian:river/artifacts"
    file = f"{address}/{PACK}/{ARTIFACT_NAME}"
    response = browser.get("/dashboard/file", params={"place": file}, headers=view)
    assert response.status_code == 200
    assert response.json() == {"parts": [["h4", None, "Opened fixture"]]}
    assert browser.get("/dashboard/view", params={"place": "guardian:unknown"}, headers=view).status_code == 404

    # Leave the pack in place to check that the profile is required anew.
    (guardian / "profile.md").unlink()
    overview = browser.get("/dashboard/view", params={"place": "guardian:river"}, headers=view)
    assert overview.status_code == 200
    assert "artifacts" not in overview.json()["display"]
    assert browser.get("/dashboard/view", params={"place": address}, headers=view).status_code == 404
    assert browser.get("/dashboard/file", params={"place": file}, headers=view).status_code == 404


@pytest.mark.parametrize(
    ("name", "source", "colored"),
    [
        ("sample.py", "return 3", True),
        ("sample.toml", 'color = "blue"', True),
        ("sample.ini", "[sample]\ncount=3", True),
        ("sample.xml", '<x attr="value"/>', True),
        ("sample.sh", '#!/bin/sh\necho "hello"', True),
        ("sample.diff", "-removed\n+added\n", True),
        ("sample.log", "return 3", False),
        ("sample.csv", "return,3", False),
        ("sample.json", '{"unfinished": 3', True),
    ],
)
def test_readable_files_are_coloured_by_name_and_others_stay_plain(artifact_browser: ArtifactBrowser, name: str, source: str, colored: bool) -> None:
    _, shop, folder, browser, view = artifact_browser
    (folder / name).write_text(source, encoding="utf-8")
    response = browser.get("/dashboard/file", params={"place": f"{repo_key(shop)}/artifacts/{PACK}/{name}"}, headers=view)
    assert response.status_code == 200
    code = response.json()["parts"][0][2]
    assert code[:2] == ["code", None]
    assert any(isinstance(part, list) and part[0] == "span" for part in code[2:]) is colored


def test_large_or_binary_text_says_why_it_is_not_shown(artifact_browser: ArtifactBrowser) -> None:
    _, shop, folder, browser, view = artifact_browser
    for name, data, expected_status, message in (
        ("large.txt", b"x" * (256 * 1024 + 1), 413, "This text is too large to show here."),
        ("binary.txt", b"x\0y", 415, "This file is not readable text."),
        ("bad.txt", b"\xff", 415, "This file is not readable text."),
    ):
        (folder / name).write_bytes(data)
        response = browser.get("/dashboard/file", params={"place": f"{repo_key(shop)}/artifacts/{PACK}/{name}"}, headers=view)
        assert (response.status_code, response.json()["detail"]) == (expected_status, message)
    (folder / "wide.md").write_bytes("# A heading".encode("utf-16"))
    response = browser.get("/dashboard/file", params={"place": f"{repo_key(shop)}/artifacts/{PACK}/wide.md"}, headers=view)
    assert response.json() == {"parts": [["h4", None, "A heading"]]}


@pytest.mark.parametrize(("name", "source"), [("sample.yaml", 'name: "fixture"\ncount: 1\n'), ("sample.diff", "+added\n-removed\n")])
def test_file_colours_survive_windows_line_endings_and_a_missing_final_break(artifact_browser: ArtifactBrowser, name: str, source: str) -> None:
    _, shop, folder, browser, view = artifact_browser
    address = f"{repo_key(shop)}/artifacts/{PACK}/{name}"
    (folder / name).write_bytes(source.encode())
    expected = browser.get("/dashboard/file", params={"place": address}, headers=view).json()
    assert "span" in str(expected)
    (folder / name).write_bytes(source.rstrip("\n").replace("\n", "\r\n").encode())
    assert browser.get("/dashboard/file", params={"place": address}, headers=view).json() == expected


def pin_pack(
    fixture: ArtifactBrowser,
    *,
    fields: dict[str, object] | None = None,
    headers: dict[str, str] | list[tuple[str, str]] | None = None,
    body: bytes | None = None,
) -> httpx.Response:
    _, shop, _, browser, view = fixture
    if fields is None:
        fields = {"place": f"{repo_key(shop)}/artifacts/{PACK}", "pinned": True}
    if headers is None:
        headers = view | {"Origin": str(browser.base_url).rstrip("/")}
    sent = json.dumps(fields).encode() if body is None else body
    pairs = headers.items() if isinstance(headers, dict) else headers
    return browser.post("/dashboard/pin", headers=[*pairs, ("Content-Type", "application/json")], content=sent)


def test_the_star_changes_only_the_pin(artifact_browser: ArtifactBrowser, monkeypatch: pytest.MonkeyPatch) -> None:
    _, shop, folder, _, _ = artifact_browser
    index = folder / "index.json"
    values = {"title": "Evidence", "description": "Sample notes", "tags": ["notes"]}
    write_json(index, values)
    sample = folder / "sample.txt"
    sample.write_bytes(b"evidence")
    for _ in range(2):
        response = pin_pack(artifact_browser)
        assert response.status_code == 204
        assert response.content == b""
        assert response.headers["Cache-Control"] == "no-store"
        assert json.loads(index.read_bytes()) == values | {"pinned": True}
    address = f"{repo_key(shop)}/artifacts/{PACK}"
    assert pin_pack(artifact_browser, fields={"place": address, "pinned": False}).status_code == 204
    assert json.loads(index.read_bytes()) == values | {"pinned": False}
    assert sample.read_bytes() == b"evidence"
    monkeypatch.setattr(_packs, "guard", lambda path: guard(path, timeout=0))
    with guard(shop):
        response = pin_pack(artifact_browser)
    assert (response.status_code, response.json()["code"]) == (409, "conflict")
    assert json.loads(index.read_bytes()) == values | {"pinned": False}
    index.write_bytes(b"{")
    response = pin_pack(artifact_browser)
    assert (response.status_code, response.json()["code"]) == (409, "conflict")
    assert index.read_bytes() == b"{"
    index.unlink()
    sample.unlink()
    folder.rmdir()
    assert pin_pack(artifact_browser).status_code == 404


def test_the_pin_route_needs_the_matching_origin_and_write_access(artifact_browser: ArtifactBrowser, state: ServiceState) -> None:
    _, _, folder, _, view = artifact_browser
    origin = ("Origin", f"http://{state.address}")
    authorized = [*view.items(), origin]
    invalid_headers: tuple[list[tuple[str, str]], ...] = (
        list(view.items()),
        [*view.items(), ("Origin", "null")],
        [*view.items(), ("Origin", "http://127.0.0.1:9091")],
        [*authorized, origin],
        [*authorized, ("Host", state.address), ("Host", state.address)],
        [("Authorization", state.authorization), origin],
        [("Authorization", "Bearer ps-" + "b" * 64), origin],
        [origin],
    )
    for headers in invalid_headers:
        response = pin_pack(artifact_browser, headers=headers)
        assert response.status_code == 403
        assert response.headers["Cache-Control"] == "no-store"
    assert json.loads((folder / "index.json").read_bytes()) == {"title": "Evidence"}
    assert pin_pack(artifact_browser).status_code == 204


def test_an_answer_token_can_star_an_artifact_from_another_address(artifact_browser: ArtifactBrowser) -> None:
    place, _, folder, _, _ = artifact_browser
    tokens = TokenStore(place.home)
    origin = {"Host": OUTSIDE, "Origin": f"https://{OUTSIDE}"}
    reader = origin | {"Authorization": f"Bearer {tokens.create('Phone', 'read').text}"}
    writer = origin | {"Authorization": f"Bearer {tokens.create('Tablet', 'read and answer').text}"}
    denied = pin_pack(artifact_browser, headers=reader)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "This token can only read."
    assert "pinned" not in json.loads((folder / "index.json").read_bytes())
    assert pin_pack(artifact_browser, headers=writer).status_code == 204
    assert json.loads((folder / "index.json").read_bytes())["pinned"] is True


def test_the_pin_route_takes_exactly_one_place_and_state(artifact_browser: ArtifactBrowser) -> None:
    _, shop, folder, _, _ = artifact_browser
    place = f"{repo_key(shop)}/artifacts/{PACK}"
    invalid: tuple[dict[str, object], ...] = (
        {},
        {"place": place},
        {"pinned": True},
        {"place": place, "pinned": True, "title": "Other"},
        {"place": place, "pinned": "true"},
        {"place": place, "pinned": None},
        {"place": place + "/sample.txt", "pinned": True},
    )
    for fields in invalid:
        response = pin_pack(artifact_browser, fields=fields)
        assert (response.status_code, response.json()["code"]) == (400, "invalid")
    for body in (b"", b"{", b"\xff"):
        response = pin_pack(artifact_browser, body=body)
        assert (response.status_code, response.json()["code"]) == (400, "invalid")
    assert json.loads((folder / "index.json").read_bytes()) == {"title": "Evidence"}


def test_every_other_dashboard_route_stays_read_only(artifact_browser: ArtifactBrowser, state: ServiceState) -> None:
    _, _, _, browser, view = artifact_browser
    for path in ("", "/view", "/limits", "/file", "/box"):
        headers = view if path in {"/view", "/limits", "/file"} else {"Authorization": state.authorization}
        route = "/dashboard" + path
        assert browser.post(route, headers=headers).status_code == (403 if path == "/box" else 405)
        assert browser.post(route, headers=headers | {"Origin": f"http://{state.address}"}).status_code == 403


def save_question(store: SessionStore, session: str, text: str = "Merge the form") -> None:
    question = f"- {text}\n  Tests passed.\n  Answers: Done | Not now\n" if text else ""
    store.save_handoff(session, "## Now\nWorking.\n\n## Needs you\n" + question, tags=store.read_handoff(session).tags)


def answer_view(browser: TestClient, view: dict[str, str]) -> dict:
    response = browser.get("/dashboard/view", headers=view)
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize("scheme", ["", "http", "https"])
def test_dashboard_answer_follows_the_question_and_first_reply(tmp_path: Path, client: TestClient, state: ServiceState, app: FastAPI, scheme: str) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "shop", guardian="river"), guardian="river")
    store = SessionStore(tmp_path)
    save_question(store, launch.session_id)
    earlier = time() - 60
    os.utime(store.read_handoff(launch.session_id).path, (earlier, earlier))
    tokens = TokenStore(tmp_path)
    if scheme:
        token = tokens.create("Phone", "read")
        view = {"Authorization": f"Bearer {token.text}", "Host": OUTSIDE}
    else:
        view = {"Authorization": f"Bearer {browser_view_key(client)}"}
    host = OUTSIDE if scheme else state.address
    headers = view | {"Origin": f"{scheme or 'http'}://{host}"}
    route = "/dashboard/answer"
    reading = answer_view(client, view)
    [need] = reading["data"]["needs"]
    identifier = need["id"]
    fields = {"need": identifier, "answer": 0, "confirmed": need["confirmed"]}
    assert reading["display"]["answers"] == {}
    post: PostServices = app.state.mail
    reader = Reader("river", launch.session_id, launch.conversation_id)
    if scheme:
        assert client.post(route, json=fields, headers=headers).status_code == 403
        assert post.letters.waiting(reader) == []
        tokens.set_right(tokens.list()[0], "read and answer")
        assert answer_view(client, view)["token"] == {"name": "Phone", "right": "read and answer"}

    for bad in (
        view,
        headers | {"Origin": "null"},
        headers | {"Origin": "https://foreign.example"},
        headers | {"Origin": f"{scheme or 'http'}://{host.split(':')[0]}:8123"},
        [("Authorization", headers["Authorization"]), ("Origin", headers["Origin"]), ("Host", host), ("Host", host)],
        [*headers.items(), ("Origin", headers["Origin"])],
    ):
        response = client.post(route, json=fields, headers=bad)
        assert (response.status_code, response.json()["code"]) == (403, "forbidden")
    if not scheme:
        assert client.post(route, json=fields, headers=headers | {"Host": OUTSIDE}).status_code == 403
        assert client.post(route, json=fields, headers=headers | {"Authorization": state.authorization}).status_code == 403
    for body in (
        {"need": identifier, "answer": 0},
        fields | {"confirmed": "NaN"},
        fields | {"confirmed": "2026-05-04"},
        fields | {"confirmed": "2026-05-04T10:15:00"},
        fields | {"answer": -1},
        fields | {"answer": 2},
        fields | {"answer": "0"},
        fields | {"need": ""},
        fields | {"extra": 0},
    ):
        response = client.post(route, json=body, headers=headers)
        assert (response.status_code, response.json()["code"]) == (400, "invalid"), body
    assert client.post(route, content=json.dumps(fields), headers=headers).status_code == 400
    assert client.post(route, json=fields | {"need": "../unknown:000000000000"}, headers=headers).status_code == 404

    assert post.letters.waiting(reader) == []
    save_question(store, launch.session_id)
    [saved] = answer_view(client, view)["data"]["needs"]
    assert saved["confirmed"] != fields["confirmed"]
    for _ in range(2):
        response = client.post(route, json=fields, headers=headers)
        assert (response.status_code, response.content, response.headers["Cache-Control"]) == (204, b"", "no-store")
    response = client.post(route, json=fields | {"answer": 1}, headers=headers)
    assert (response.status_code, response.json()) == (409, {"code": "conflict", "detail": "Another answer was sent first. Nothing more was sent. ✓ Done"})
    [letter] = post.letters.waiting(reader)
    assert letter.first_line == "Done"

    def shown() -> dict:
        return answer_view(client, view)["display"]["answers"]

    assert shown() == {identifier: {"answer": "Done", "state": "new"}}
    if scheme:
        read_only = tokens.create("Reader", "read")
        reading = answer_view(client, view | {"Authorization": f"Bearer {read_only.text}"})
        assert reading["display"]["answers"] == {identifier: {"answer": "Done", "state": "new"}}
    client.post(f"{LETTERS}/{letter.letter_id}/take", headers=proof(launch)).raise_for_status()
    assert shown() == {identifier: {"answer": "Done", "state": "taken"}}
    client.post(f"{LETTERS}/{letter.letter_id}/done", headers=proof(launch), json={"note": "Read"}).raise_for_status()
    assert shown() == {identifier: {"answer": "Done", "state": "done"}}
    assert client.post(route, json=fields, headers=headers).status_code == 204
    assert client.post(route, json=fields | {"answer": 1}, headers=headers).status_code == 409
    save_question(store, launch.session_id, "")
    save_question(store, launch.session_id)
    assert shown() == {}
    [reasked] = answer_view(client, view)["data"]["needs"]
    assert reasked["id"] == identifier
    assert client.post(route, json=fields, headers=headers).status_code == 404
    assert post.letters.waiting(reader) == []
    assert client.post(route, json=fields | {"confirmed": reasked["confirmed"], "answer": 1}, headers=headers).status_code == 204
    [second] = post.letters.waiting(reader)
    assert second.first_line == "Not now"
    assert second.letter_id != letter.letter_id
    client.post(f"{LETTERS}/{second.letter_id}/take", headers=proof(launch)).raise_for_status()
    client.post(f"{LETTERS}/{second.letter_id}/done", headers=proof(launch), json={"note": "Read"}).raise_for_status()
    save_question(store, launch.session_id, "Merge the revised form")
    assert client.post(route, json=fields, headers=headers).status_code == 404
    [updated] = answer_view(client, view)["data"]["needs"]
    assert updated["id"] != identifier
    save_question(store, launch.session_id, "")
    assert client.post(route, json=fields | {"need": updated["id"]}, headers=headers).status_code == 404
    assert answer_view(client, view)["data"]["needs"] == []
    assert post.letters.waiting(reader) == []


@pytest.mark.parametrize("route", ["/dashboard/answer", "/dashboard/keep", "/dashboard/pin", "/dashboard/letter/change"])
@pytest.mark.parametrize(("revoke", "status_code"), [(False, 403), (True, 401)])
def test_outside_write_checks_the_token_again_after_the_body(tmp_path: Path, client: TestClient, app: FastAPI, revoke: bool, status_code: int, route: str) -> None:
    launch = caller(tmp_path, mailbox(tmp_path, "shop", guardian="river"), guardian="river")
    save_question(SessionStore(tmp_path), launch.session_id)
    tokens = TokenStore(tmp_path)
    token = tokens.create("Phone", "read and answer")
    view = {"Authorization": f"Bearer {token.text}", "Host": OUTSIDE}
    [need] = answer_view(client, view)["data"]["needs"]
    post: PostServices = app.state.mail
    reader = Reader("river", launch.session_id, launch.conversation_id)
    packs = _packs.guardian_packs(tmp_path, "river")
    if route in {"/dashboard/keep", "/dashboard/letter/change"}:
        identifier = letter_with_file(post, reader, Mailbox(guardian="river"), "notes.txt", b"notes")
        fields = {"id": identifier}
        if route.endswith("/change"):
            letter = post.inbox.current(identifier)
            assert letter is not None
            fields |= {"action": "delete", "revision": letter.revision}
    elif route == "/dashboard/pin":
        packs.create(title="Notes")
        [pack_id] = packs.ids()
        fields = {"place": f"guardian:river/artifacts/{pack_id}", "pinned": True}
    else:
        fields = {"need": need["id"], "answer": 0, "confirmed": need["confirmed"]}
    changed = False

    async def request() -> httpx.Response:
        async def chunks() -> AsyncIterator[bytes]:
            nonlocal changed
            yield json.dumps(fields).encode()
            current = tokens.list()[0]
            if revoke:
                tokens.revoke(current)
            else:
                tokens.set_right(current, "read")
            changed = True

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=f"https://{OUTSIDE}") as transport:
            return await transport.post(route, headers=view | {"Origin": f"https://{OUTSIDE}", "Content-Type": "application/json"}, content=chunks())

    reply = asyncio.run(request())
    assert changed
    assert (reply.status_code, reply.json()["code"]) == (status_code, {401: "unauthorized", 403: "forbidden"}[status_code])
    if route == "/dashboard/keep":
        assert not _packs.guardian_packs(tmp_path, "river").ids()
    elif route == "/dashboard/pin":
        [pack_id] = packs.ids()
        saved = packs.find(pack_id)
        assert saved is not None
        assert saved.get("pinned") is not True
    elif route.endswith("/change"):
        unchanged = post.inbox.current(str(fields["id"]))
        assert unchanged is not None
        assert unchanged.revision == fields["revision"]
    else:
        assert post.letters.waiting(reader) == []


def test_dashboard_answer_waits_for_a_closed_session_or_refuses_if_post_is_stopped(tmp_path: Path, state: ServiceState) -> None:
    stores = Stores(tmp_path)
    session = stores.sessions.create_session("river", "claude", "claude-a", tmp_path)
    save_question(stores.sessions, session.id)
    for available in (False, True):
        opening = open_test_post(tmp_path, session_exists=stores.sessions.session_exists) if available else nullcontext(None)
        with opening as post, open_test_app(state, lambda: None, stores, post, safe=MissingSafe()) as app, TestClient(app, base_url=f"http://{state.address}") as browser:
            view = {"Authorization": f"Bearer {browser_view_key(browser, {'Authorization': state.authorization})}"}
            [need] = answer_view(browser, view)["data"]["needs"]
            assert need["chat_closed"]
            response = browser.post("/dashboard/answer", json={"need": need["id"], "answer": 1, "confirmed": need["confirmed"]}, headers=view | {"Origin": f"http://{state.address}"})
            assert response.status_code == (204 if available else 503)
            if post is not None:
                sent = {need["id"]: {"answer": "Not now", "state": "new"}}
                assert answer_view(browser, view)["display"]["answers"] == sent
                post.index.available = False
                assert answer_view(browser, view)["display"]["answers"] is None
                post.index.available = True
                assert answer_view(browser, view)["display"]["answers"] == sent
            else:
                assert answer_view(browser, view)["display"]["answers"] is None


def test_dashboard_token_reads_waiting_and_finished_letters_and_files(tmp_path: Path, app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    project = mailbox(tmp_path, "shop")
    post: PostServices = app.state.mail
    holder = caller(tmp_path, project, open_chat=True)
    reader = Reader("keeper", holder.session_id, holder.conversation_id)
    content = b"<p>Saved page</p>"
    monkeypatch.setattr(_file_kinds, "TEXT_LIMIT", 24)
    monkeypatch.setattr(_file_kinds, "FILE_LIMIT", 48)
    big = b"x" * 25
    huge = b"y" * 49

    def part(identifier: str, name: str, data: bytes) -> dict:
        return {"part_id": identifier, "display_name": name, "size": len(data), "digest": hashlib.sha256(data).hexdigest(), "type": "image/png"}

    manifest = Manifest.model_validate({"text": "Fixture letter\r\n\r\nDetails", "parts": [part("10", "shop.html", content), part("2", "big.txt", big), part("11", "huge.txt", huge)]})
    destination = Mailbox(guardian="keeper")
    with post.letters.upload(reader, destination, "waiting", manifest) as upload:
        for identifier, data in (("10", content), ("2", big), ("11", huge)):
            upload.start(identifier)
            upload.write(data)
            upload.end()
    waiting = upload.letter_id
    with post.letters.upload(reader, destination, "newer", Manifest(text="Newer letter")) as newer_upload:
        pass
    with post.letters.upload(reader, destination, "finished", Manifest(text="Finished one")) as finished_upload:
        pass
    finished = finished_upload.letter_id
    assert waiting
    assert finished
    post.letters.take(reader, finished)
    post.letters.finish(reader, finished)
    attention_manifest = Manifest.model_validate({"text": "Needs you", "parts": [part("0", "notice.txt", b"notice")]})
    with post.letters.upload(reader, Mailbox(guardian="missing", repository=project), "needs", attention_manifest) as attention:
        attention.start("0")
        attention.write(b"notice")
        attention.end()

    outside = {"Host": OUTSIDE, "Authorization": f"Bearer {TokenStore(tmp_path).create('Phone', 'read').text}"}
    assert client.get("/dashboard/file", params={"place": f"letters/{waiting}/10"}, headers={"Host": OUTSIDE}).status_code == 401
    overview = client.get("/dashboard/view", headers=outside).json()
    assert [row["id"] for row in overview["data"]["letters"]] == [attention.letter_id]
    assert overview["display"]["letter_count"] == 4
    assert overview["display"]["work"][f"letter:{attention.letter_id}"]["file_count"] == 1
    shelf = client.get("/dashboard/view", params={"place": "letters"}, headers=outside).json()["display"]["letters"]
    assert [row["id"] for row in shelf["rows"]] == [f"letter:{attention.letter_id}", f"letter:{newer_upload.letter_id}", f"letter:{waiting}", f"letter:{finished}"]
    assert [(item["id"], item["count"]) for item in shelf["filters"]] == [("all", 4), ("needs", 1), ("work", 2), ("done", 1)]
    assert shelf["rows"][0]["subtitle"] == "keeper → missing · shop"
    envelope = post.inbox.letter(waiting).envelope
    assert shelf["rows"][2] == {
        "id": f"letter:{waiting}",
        "title": "Fixture letter",
        "subtitle": "keeper → keeper",
        "mark": "letter",
        "tags": ["all", "work"],
        "value": "Waiting",
        "tally": "3 files",
        "received": shelf["rows"][2]["received"],
        "revision": envelope.revision,
        "state": "new",
        "guardian": "keeper",
    }
    received = datetime.fromtimestamp(envelope.saved_at, UTC).astimezone()
    assert shelf["rows"][2]["received"] == f"{received:%a} {received.day} {received:%b}, {received:%H:%M}"

    whole = client.get("/dashboard/letter", params={"id": waiting}, headers=outside).json()
    assert whole["text"] == "Fixture letter\n\nDetails"
    large, page, oversized = whole["files"]
    assert (page["name"], page["sizeText"], page["kind"]) == ("shop.html", "17 B", "page")

    def read_file(place: str, **params: str) -> httpx.Response:
        return client.get("/dashboard/file", params={"place": place, **params}, headers=outside)

    opened = read_file(page["address"]).json()
    box = TestClient(app).get("/dashboard/box", params={"page": opened["box"]}, headers={"Host": OUTSIDE})
    assert "sandbox allow-scripts" in box.headers["content-security-policy"]
    assert box.content.startswith(content)
    assert read_file(large["address"], download="true").content == big
    large_part = post.inbox.attachment(waiting, "2")
    large_part.stream.close()
    large_part.path.write_bytes(b"z" * len(big))
    assert read_file(large["address"]).status_code == 413
    owner_copy = client.post("/post/owner/inbox", json={"action": "file", "letter_id": waiting, "part_id": "11"})
    assert owner_copy.content == huge
    oversized_part = post.inbox.attachment(waiting, "11")
    oversized_part.stream.close()
    oversized_part.path.write_bytes(b"z" * len(huge))
    refused = read_file(oversized["address"], download="true")
    assert refused.status_code == 413
    assert refused.json()["detail"] == "This file is too large to download here. Save it from Inbox in the Legion menu."
    page_part = post.inbox.attachment(waiting, "10")
    page_part.stream.close()
    page_part.path.write_bytes(b"X" + content[1:])
    assert read_file(page["address"], download="true").status_code == 503
    assert read_file(f"letters/{waiting}/missing").status_code == 404
    assert read_file(f"letters/{waiting}/../page").status_code == 404

    row = post.inbox.current(waiting)
    assert row is not None
    assert row.state == "new"
    assert post.inbox.change(InboxSelection(letter_id=waiting, revision=row.revision), "delete")
    assert read_file(page["address"], download="true").status_code == 404
    assert client.get("/dashboard/letter", params={"id": waiting}, headers=outside).status_code == 404


@pytest.mark.parametrize("letter_state", ["needs", "waiting", "taken", "done"])
@pytest.mark.parametrize("action", ["give", "put_back", "delete"])
def test_dashboard_changes_a_letter_at_its_shown_revision(tmp_path: Path, app: FastAPI, client: TestClient, state: ServiceState, letter_state: str, action: str) -> None:
    project = mailbox(tmp_path, "shop")
    keeper = caller(tmp_path, project, open_chat=True)
    caller(tmp_path, mailbox(tmp_path, "studio", guardian="stone"), guardian="stone")
    post: PostServices = app.state.mail
    reader = Reader("keeper", keeper.session_id, keeper.conversation_id)
    destination = Mailbox(guardian="missing" if letter_state == "needs" else "keeper")
    identifier = letter_with_file(post, reader, destination, "notes.txt", b"notes")
    if letter_state in {"taken", "done"}:
        post.letters.take(reader, identifier)
    if letter_state == "done":
        post.letters.finish(reader, identifier)

    local = {"Authorization": f"Bearer {browser_view_key(client, {'Authorization': state.authorization})}"}
    [row] = client.get("/dashboard/view", params={"place": "letters"}, headers=local).json()["display"]["letters"]["rows"]
    body = {"id": identifier, "revision": row["revision"], "action": action}
    if action == "give":
        body["guardian"] = "stone"
    tokens = TokenStore(tmp_path)
    read = {"Host": OUTSIDE, "Origin": f"https://{OUTSIDE}", "Authorization": f"Bearer {tokens.create('Tablet', 'read').text}"}
    write = read | {"Authorization": f"Bearer {tokens.create('Phone', 'read and answer').text}"}
    route = "/dashboard/letter/change"
    denied = client.post(route, json=body, headers=read)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "This token can only read."
    assert client.post(route, json=body, headers=write | {"Origin": "https://foreign.example"}).status_code == 403
    assert client.post(route, content=b" " * (64 * 1024 + 1), headers=write).status_code == 413

    reply = client.post(route, json=body, headers=local | {"Origin": f"http://{state.address}"} if action == "put_back" else write)
    if (action == "give" and letter_state == "done") or (action == "put_back" and letter_state != "taken"):
        assert reply.status_code == 409
        unchanged = post.inbox.current(identifier)
        assert unchanged is not None
        assert unchanged.revision == row["revision"]
        return
    assert reply.status_code == 200
    assert reply.json()["detail"] == {"give": "Given to Stone", "put_back": "Put back", "delete": "Deleted"}[action]
    repeated = client.post(route, json=body, headers=write)
    current = post.inbox.current(identifier)
    if action == "delete":
        assert current is None
        assert repeated.status_code == 404
        assert repeated.json()["detail"] == "This letter is already deleted."
        assert client.get("/dashboard/file", params={"place": f"letters/{identifier}/file"}, headers=local).status_code == 404
    else:
        assert current is not None
        assert current.state == "new"
        assert current.destination.guardian == ("stone" if action == "give" else "keeper")
        assert reply.headers["Legion-Letter-Revision"] == current.revision
        assert repeated.headers["Legion-Letter-Revision"] == current.revision
        assert repeated.status_code == 409
        assert repeated.json()["detail"] == f"This letter is waiting for {'Stone' if action == 'give' else 'Keeper'}. Nothing was changed."


def test_dashboard_boxes_channel_html_without_scripts(tmp_path: Path, app: FastAPI, client: TestClient, state: ServiceState) -> None:
    post: PostServices = app.state.mail
    project = mailbox(tmp_path, "shop")
    caller(tmp_path, project)
    caps = Capabilities(incoming=frozenset({"text", "files"}), outgoing=frozenset({"text"}), modes=frozenset({"simple"}))
    set_test_channel(post, Channel(id="fern", name="Fern", mode="simple", writer="owner", capabilities=caps, binding=TEST_BINDING))
    set_test_topic(post, "fern", Topic(name="Talk", purpose="talk", guardians=frozenset({"keeper"})))
    html = b"<script>document.body.textContent='changed'</script><p>Hello</p>"
    manifest = Manifest.model_validate({"text": "A page", "parts": [{"part_id": "page", "display_name": 'café "shop".html', "size": len(html), "digest": hashlib.sha256(html).hexdigest()}]})
    with post.channel.bring(skill_source(post, "fern"), OutsideMessage(id="page", writer="owner", written_at=time()), manifest) as brought:
        brought.upload.start("page")
        brought.upload.write(html)
        brought.upload.end()
    assert brought.receipt
    assert brought.receipt.letter_id
    view = {"Authorization": f"Bearer {browser_view_key(client)}"}
    params = {"place": f"letters/{brought.receipt.letter_id}/page"}
    opening = client.get("/dashboard/file", params=params, headers=view).json()
    assert opening["scripts"] is False
    box = TestClient(app, base_url=f"http://{state.address}").get("/dashboard/box", params={"page": opening["box"]})
    assert box.headers["content-security-policy"].endswith("; sandbox")
    assert "script-src" not in box.headers["content-security-policy"]
    assert box.content == html
    download = client.get("/dashboard/file", params=params | {"download": "true"}, headers=view)
    assert download.content == html
    assert download.headers["content-type"] == "application/octet-stream"
    assert download.headers["content-disposition"] == "attachment; filename*=UTF-8''caf%C3%A9%20%22shop%22.html"


@pytest.mark.parametrize("where", ["project", "guardian", "changed"])
def test_dashboard_keeps_letter_as_one_artifact(tmp_path: Path, app: FastAPI, client: TestClient, state: ServiceState, where: str) -> None:
    project = mailbox(tmp_path, "shop")
    sender = caller(tmp_path, project, open_chat=True)
    reads = Reads(SessionStore(tmp_path), sender)
    reads.record(str(project), "tag", reads.generation, repository=project)
    reader = Reader("keeper", sender.session_id, sender.conversation_id)
    post: PostServices = app.state.mail
    destination = Mailbox(repository=project) if where == "project" else Mailbox(guardian="keeper")
    content = b"fixture"
    names = {"repeat": "letter.txt", "ordinary": "reference .txt", "index": "index.json", "device": "CON"}
    parts = [{"part_id": identifier, "display_name": name, "size": len(content), "digest": hashlib.sha256(content).hexdigest()} for identifier, name in names.items()]
    with post.letters.upload(reader, destination, "keep", Manifest.model_validate({"text": "\r\nFixture letter\r\nDetails", "parts": parts})) as upload:
        for identifier in names:
            upload.start(identifier)
            upload.write(content)
            upload.end()
    letter_id = upload.letter_id
    assert letter_id
    local = {"Authorization": f"Bearer {browser_view_key(client)}", "Origin": f"http://{state.address}"}
    read = {"Host": OUTSIDE, "Origin": f"https://{OUTSIDE}", "Authorization": f"Bearer {TokenStore(tmp_path).create('Reader', 'read').text}"}
    answer = read | {"Authorization": f"Bearer {TokenStore(tmp_path).create('Tablet', 'read and answer').text}"}
    payload = {"id": letter_id}
    route = "/dashboard/keep"
    assert client.post(route, json=payload, headers=read).status_code == 403
    assert client.post(route, json=payload, headers=answer | {"Origin": "https://elsewhere.example"}).status_code == 403
    if where == "changed":
        part = post.inbox.attachment(letter_id, "ordinary")
        part.stream.close()
        part.path.write_bytes(b"changed")
        assert client.post(route, json=payload, headers=local).status_code == 503
        assert not _packs.guardian_packs(tmp_path, "keeper").ids()
        assert not list(_packs.guardian_packs(tmp_path, "keeper").folder.glob(".keep-*"))
        return
    packs = _packs.project_packs(project) if where == "project" else _packs.guardian_packs(tmp_path, "keeper")
    stale = packs.folder / ".keep-dead0000"
    stale.mkdir(parents=True)
    (stale / "unfinished").write_bytes(b"partial copy")
    saved = client.post(route, json=payload, headers=answer if where == "project" else local)
    assert saved.status_code == 204
    assert not stale.exists()
    view = {"Authorization": local["Authorization"]}
    detail = client.get("/dashboard/letter", params=payload, headers=view).json()
    address = detail["keep"]["address"]
    assert address.startswith("guardian:keeper/artifacts/" if where == "guardian" else repo_key(project) + "/artifacts/")
    assert address.endswith("-" + letter_id[:4])
    assert client.post(route, json=payload, headers=local).status_code == 204
    assert detail["keep"]["saved"] is True
    listing = client.get("/dashboard/view", params={"place": address.rsplit("/", 1)[0]}, headers=view).json()
    assert listing["display"]["artifacts"]["rows"][0]["title"] == "Fixture letter"
    for name, expected in (("letter.txt", b"\r\nFixture letter\r\nDetails"), ("letter-2.txt", content), ("reference .txt", content), ("index-2.json", content), ("_CON", content)):
        assert client.get("/dashboard/file", params={"place": f"{address}/{name}", "download": "true"}, headers=view).content == expected
    # A pack at this ID with the same names and sizes but different bytes is a different copy.
    other_copy = packs.folder / address.rsplit("/", 1)[1] / "reference .txt"
    other_copy.write_bytes(b"changed")
    assert client.get("/dashboard/letter", params=payload, headers=view).json()["keep"]["saved"] is False
    assert client.post(route, json=payload, headers=local).status_code == 409
    assert other_copy.read_bytes() == b"changed"
    row = post.inbox.current(letter_id)
    assert row is not None
    assert row.state == "new"
    assert post.inbox.change(InboxSelection(letter_id=letter_id, revision=row.revision), "delete")
    assert client.post(route, json=payload, headers=local).status_code == 404


def letter_with_file(post: PostServices, reader: Reader, destination: Mailbox, name: str, chunk: bytes, copies: int = 1) -> str:
    digest = hashlib.sha256()
    for _ in range(copies):
        digest.update(chunk)
    manifest = Manifest.model_validate({"text": "Fixture letter", "parts": [{"part_id": "file", "display_name": name, "size": len(chunk) * copies, "digest": digest.hexdigest()}]})
    with post.letters.upload(reader, destination, name, manifest) as upload:
        upload.start("file")
        for _ in range(copies):
            upload.write(chunk)
        upload.end()
    assert upload.letter_id
    return upload.letter_id


@pytest.mark.parametrize(("name", "copies", "missing", "status"), [("lost.txt", 1, True, 503), ("wide.md", 1, False, 204), ("large.mp4", 101, False, 413)])
def test_keep_uses_storage_size_and_leaves_no_partial_artifact(tmp_path: Path, app: FastAPI, client: TestClient, state: ServiceState, name: str, copies: int, missing: bool, status: int) -> None:
    sender = caller(tmp_path, mailbox(tmp_path, "shop"), open_chat=True)
    reader = Reader("keeper", sender.session_id, sender.conversation_id)
    post: PostServices = app.state.mail
    data = b"x" * (1024**2)
    identifier = letter_with_file(post, reader, Mailbox(guardian="keeper"), name, data, copies)
    if missing:
        attachment = post.inbox.attachment(identifier, "file")
        attachment.stream.close()
        attachment.path.unlink()
    view = {"Authorization": f"Bearer {browser_view_key(client)}"}
    reply = client.post("/dashboard/keep", json={"id": identifier}, headers=view | {"Origin": f"http://{state.address}"})
    assert reply.status_code == status
    if status == 204:
        address = client.get("/dashboard/letter", params={"id": identifier}, headers=view).json()["keep"]["address"]
        place = f"{address}/{name}"
        assert client.get("/dashboard/file", params={"place": place}, headers=view).status_code == 413
        assert client.get("/dashboard/file", params={"place": place, "download": "true"}, headers=view).content == data
    else:
        shelf = client.get("/dashboard/view", params={"place": "guardian:keeper/artifacts"}, headers=view)
        assert shelf.json()["display"]["artifacts"]["count"] == "0"


@pytest.mark.parametrize(("interruption", "status"), [("deleted", 404), ("revoked", 401), ("full", 507)])
def test_keep_checks_the_letter_and_token_after_copy(tmp_path: Path, app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch, interruption: str, status: int) -> None:
    sender = caller(tmp_path, mailbox(tmp_path, "shop"), open_chat=True)
    reader = Reader("keeper", sender.session_id, sender.conversation_id)
    post: PostServices = app.state.mail
    identifier = letter_with_file(post, reader, Mailbox(guardian="keeper"), "evidence.txt", b"data")
    tokens = TokenStore(tmp_path)
    token = tokens.create("Tablet", "read and answer")
    original = OwnerInbox.attachment

    def during_copy(inbox: OwnerInbox, letter_id: str, part_id: str) -> Attachment:
        with guard(tmp_path, timeout=0):
            pass  # Copying must leave the Guardian artifact guard available.
        if interruption == "full":
            raise OSError(errno.ENOSPC, "Fixture disk full")
        part = original(inbox, letter_id, part_id)
        if interruption == "deleted":
            row = inbox.current(letter_id)
            assert row is not None
            assert inbox.change(InboxSelection(letter_id=letter_id, revision=row.revision), "delete")
        else:
            tokens.revoke(tokens.list()[0])
        return part

    monkeypatch.setattr(OwnerInbox, "attachment", during_copy)
    headers = {"Host": OUTSIDE, "Origin": f"https://{OUTSIDE}", "Authorization": f"Bearer {token.text}"}
    reply = client.post("/dashboard/keep", json={"id": identifier}, headers=headers)
    assert reply.status_code == status
    if interruption == "full":
        assert reply.json()["detail"] == "Post storage is full"
    packs = _packs.guardian_packs(tmp_path, "keeper")
    assert not packs.ids()
    assert not list(packs.folder.glob(".keep-*"))


def test_guardian_keeps_only_a_letter_it_may_read(tmp_path: Path, state: ServiceState, app: FastAPI, client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    project = mailbox(tmp_path, "shop")
    keeper = caller(tmp_path, project, open_chat=True)
    other = caller(tmp_path, mailbox(tmp_path, "other", guardian="other"), guardian="other", open_chat=True)
    reader = Reader("other", other.session_id, other.conversation_id)
    post: PostServices = app.state.mail
    identifier = letter_with_file(post, reader, Mailbox(guardian="keeper"), "evidence.txt", b"data")
    monkeypatch.setattr(_inbox_tools, "post_http", lambda _: nullcontext(client))
    folder = ServiceFolder(tmp_path)

    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as mcp:
            fields = {"action": "keep", "scope": "guardian", "letter_id": identifier}
            refused = await mcp.call_tool("artifacts", fields | {"session": other.call_id})
            assert refused.isError
            wrong_scope = await mcp.call_tool("artifacts", fields | {"scope": "repo", "session": keeper.call_id})
            assert wrong_scope.isError
            assert "Use scope guardian" in str(wrong_scope.content)
            saved = await mcp.call_tool("artifacts", fields | {"session": keeper.call_id})
            assert not saved.isError, saved.content
            repeated = await mcp.call_tool("artifacts", fields | {"session": keeper.call_id})
            assert repeated.structuredContent == saved.structuredContent
            assert saved.structuredContent is not None
            result = saved.structuredContent["result"]["pack"]
            assert result["title"] == "Fixture letter"
            assert result["files"] == [{"name": "evidence.txt", "size": 4}, {"name": "letter.txt", "size": 14}]

    folder.publish(state)
    with folder.acquire():
        asyncio.run(check())
