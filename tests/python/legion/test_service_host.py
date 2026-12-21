import os
import stat
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import httpx
from filelock import FileLock
from starlette.applications import Starlette
from starlette.testclient import TestClient

from legion.core._process import ProcessInfo
from legion.host._host import Host


def test_host_publishes_private_state_only_when_ready_and_removes_it(tmp_path: Path) -> None:
    now = datetime(2026, 1, 1, tzinfo=UTC)
    host = Host(tmp_path, lookup_start=lambda _pid: now)
    state = tmp_path / ".legion/service/state.json"
    process = ProcessInfo(42, 1, "python", now)
    messages: list[str] = []

    def serve(door: Callable[[int, Callable[[], None]], Starlette], ready: Callable[[int], None]) -> None:
        assert not state.exists()
        ready(9090)
        if os.name != "nt":
            assert stat.S_IMODE(state.stat().st_mode) == 0o600
        shutdowns: list[bool] = []
        with TestClient(door(9090, lambda: shutdowns.append(True)), base_url="http://127.0.0.1:9090") as client:
            headers = {"Authorization": "Bearer " + "a" * 64}
            assert client.get("/status").status_code == 403
            assert client.post("/stop", headers={**headers, "Origin": ""}).status_code == 403
            assert client.post("/stop", headers={**headers, "Host": "localhost:9090"}).status_code == 403
            assert client.post("/stop", headers=[*headers.items(), ("Host", "127.0.0.1:9090"), ("Host", "other")]).status_code == 403
            assert not shutdowns
            response = client.get("/status", headers=headers)
            assert response.status_code == 200
            assert response.json()["pid"] == 42
            assert "key" not in response.json()
            assert client.get("/docs", headers=headers).status_code == 404
            assert client.get("/openapi.json", headers=headers).status_code == 404
            assert client.post("/stop", headers=headers).status_code == 204
            assert shutdowns == [True]

            def request_to_door(request: httpx.Request) -> httpx.Response:
                return client.request(request.method, request.url, headers=request.headers)

            with httpx.Client(transport=httpx.MockTransport(request_to_door)) as status_client:
                status = host.status(status_client)
                assert status.code == 0
                assert "version 1.2.3, PID 42" in status.message

    result = host.run(process=process, version="1.2.3", clock=lambda: now, key_source=lambda: "a" * 64, log=messages.append, serve=serve)
    assert result.code == 0
    assert not state.exists()
    assert len(messages) == 2


def test_status_and_stop_ignore_state_without_a_held_lock(tmp_path: Path) -> None:
    host = Host(tmp_path)
    state = tmp_path / ".legion/service/state.json"
    state.parent.mkdir(parents=True)
    state.write_text("{}", encoding="utf-8")

    def unexpected_request(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("an unlocked state file should never be contacted")

    with httpx.Client(transport=httpx.MockTransport(unexpected_request)) as client:
        assert host.status(client).code == 1
        assert host.stop(client).message == "skip: Legion service (already stopped)"
    assert state.exists()


def test_status_says_running_without_an_answer_during_start(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.folder.mkdir(parents=True)
    with FileLock(host.lock_path, preserve_lock_file=True), httpx.Client() as client:
        assert host.status(client).code == 2
        assert host.stop(client).code == 2
