import os
import stat
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

import httpx
import pytest
from fastapi.testclient import TestClient
from filelock import FileLock
from pydantic import SecretStr

from legion.core._process import ProcessInfo
from legion.host.__main__ import build_container
from legion.host._door import make_app
from legion.host._host import (
    Health,
    HomePaths,
    Host,
    ServiceLock,
    ServiceState,
    StateStore,
)


class FakeRunner:
    def __init__(self) -> None:
        self.serve: Callable[[Callable[[int], ServiceState], Callable[[ServiceState], None]], None] = lambda _make_state, _ready: None

    def handle_interrupts(self) -> nullcontext[None]:
        return nullcontext()


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def messages() -> list[str]:
    return []


@pytest.fixture
def host(tmp_path: Path, runner: FakeRunner, messages: list[str]) -> Host:
    paths = HomePaths(tmp_path)
    now = datetime(2026, 1, 1, tzinfo=UTC)
    return Host(paths, lambda: now, lambda: "a" * 64, messages.append, StateStore(paths), ServiceLock(paths), runner, lookup_start=lambda _pid: now)


def test_host_publishes_private_state_only_when_ready_and_removes_it(tmp_path: Path, host: Host, runner: FakeRunner, messages: list[str]) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    state = tmp_path / ".legion/service/state.json"
    process = ProcessInfo(42, 1, "python", now)

    def serve(make_state: Callable[[int], ServiceState], ready: Callable[[ServiceState], None]) -> None:
        assert not state.exists()
        publication = make_state(9090)
        ready(publication)
        if os.name != "nt":
            assert stat.S_IMODE(state.stat().st_mode) == 0o600
        shutdowns: list[bool] = []
        with TestClient(make_app(publication, lambda: shutdowns.append(True)), base_url="http://127.0.0.1:9090") as client:
            headers = {"Authorization": "Bearer " + "a" * 64}
            assert client.get("/status").status_code == 403
            assert client.get("/unknown").status_code == 403
            assert client.get("/unknown", headers={**headers, "Origin": ""}).status_code == 403
            assert client.get("/unknown", headers={**headers, "Host": "localhost:9090"}).status_code == 403
            assert client.get("/unknown", headers=headers).status_code == 404
            assert client.get("/status", headers=[*headers.items(), *headers.items()]).status_code == 403
            assert client.post("/stop", headers={**headers, "Origin": ""}).status_code == 403
            assert client.post("/stop", headers={**headers, "Host": "localhost:9090"}).status_code == 403
            assert client.post("/stop", headers=[*headers.items(), ("Host", "127.0.0.1:9090"), ("Host", "other")]).status_code == 403
            assert not shutdowns
            response = client.get("/status", headers=headers)
            assert response.status_code == 200
            assert response.json()["pid"] == 42
            assert "key" not in response.json()
            assert client.get("/docs", headers=headers).status_code == 404
            assert client.get("/redoc", headers=headers).status_code == 404
            assert client.get("/openapi.json", headers=headers).status_code == 404
            assert client.head("/status", headers=headers).status_code == 200
            assert client.post("/stop", headers=headers).status_code == 204
            assert shutdowns == [True]

            def request_to_door(request: httpx.Request) -> httpx.Response:
                return client.request(request.method, request.url, headers=request.headers)

            with httpx.Client(transport=httpx.MockTransport(request_to_door)) as status_client:
                status = host.status(status_client)
                assert status.code == 0
                assert "version 1.2.3, PID 42" in status.message

    runner.serve = serve
    result = host.run(process=process, version="1.2.3")
    assert result.code == 0
    assert not state.exists()
    assert len(messages) == 2


def test_status_and_stop_ignore_state_without_a_held_lock(tmp_path: Path, host: Host) -> None:
    state = tmp_path / ".legion/service/state.json"
    state.parent.mkdir(parents=True)
    state.write_text("{}", encoding="utf-8")

    def unexpected_request(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("an unlocked state file should never be contacted")

    with httpx.Client(transport=httpx.MockTransport(unexpected_request)) as client:
        assert host.status(client).code == 1
        assert host.stop(client).message == "skip: Legion service (already stopped)"
    assert state.exists()


def test_status_says_running_without_an_answer_during_start(host: Host) -> None:
    host.paths.folder.mkdir(parents=True)
    with FileLock(host.paths.lock, preserve_lock_file=True), httpx.Client() as client:
        assert host.status(client).code == 2
        assert host.stop(client).code == 2


def test_run_waits_for_a_brief_lock_holder(host: Host) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    host.paths.folder.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with FileLock(host.paths.lock, preserve_lock_file=True):
            running = pool.submit(host.run, process=ProcessInfo(42, 1, "python", now), version="1.2.3")
            # Give run time to reject the held lock before releasing it.
            try:
                running.result(timeout=0.2)  # wait-ok: exercise the transient lock hold
            except TimeoutError:
                pass
            else:
                raise AssertionError("run refused while another command briefly held the lock")
        assert running.result(timeout=2).code == 0


def test_door_disables_telemetry_even_when_automatic_setup_is_requested(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    now = datetime(2026, 1, 1, tzinfo=UTC)
    state = ServiceState(port=9090, health=Health(pid=42, process_started_at=now, started_at=now, version="1.2.3"), key=SecretStr("a" * 64))
    app = make_app(state, lambda: None)

    for signal in ("tracing", "metrics", "logs", "auto_configure"):
        assert app._telemetry.get(signal) is False


def test_container_builds_service_host_for_the_selected_home(tmp_path: Path) -> None:
    with build_container(tmp_path) as container:
        host: Optional[Host] = container.resolve(Host)
        assert host is not None
        assert host is container.resolve(Host)
        assert host.paths.state == tmp_path / ".legion/service/state.json"
        assert host.state.path == host.paths.state
        assert host.lock.path == host.paths.lock
        assert host.clock().tzinfo is UTC
        if len(host.key_source()) != 64:
            pytest.fail("the service key source did not return 64 characters")
