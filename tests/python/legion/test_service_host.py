import logging
import os
import socket
import stat
import sys
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from fastapi.testclient import TestClient
from filelock import FileLock
from legion.core._home import settings_path
from legion.core._launch_record import launch_path
from legion.host.__main__ import main
from legion.host._container import build_container
from legion.host._health import Health
from legion.host._host import Host
from legion.host._host_client import HostClient
from legion.host._runner import Ready
from legion.host._server import ServerRunner
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.stores import Stores
from missing_safe import MissingSafe
from post_fixtures import caller, mailbox, open_test_app
from pydantic import SecretStr


class FakeRunner:
    def __init__(self) -> None:
        self.serve: Callable[[Callable[[int], ServiceState], Ready, int | None], None] = Mock()

    def handle_interrupts(self) -> nullcontext[None]:
        return nullcontext()


@pytest.mark.usefixtures("no_file_retry_delay")
def test_unreadable_launch_note_leaves_healthy_call_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    stores = Stores(tmp_path)
    repo = mailbox(tmp_path, "target")
    healthy = caller(tmp_path, repo)
    ended = caller(tmp_path, repo)
    unreadable = launch_path(tmp_path, "0" * 32)
    unreadable.mkdir()
    launch_path(tmp_path, ended.launch_id).unlink()
    glob = Path.glob

    def unreadable_first(path: Path, pattern: str) -> Iterator[Path]:
        matches = glob(path, pattern)
        if path == unreadable.parent and pattern == "*.launch":
            return iter(sorted(matches))
        return matches

    with monkeypatch.context() as patch:
        patch.setattr(Path, "glob", unreadable_first)
        assert GuardianCaller(stores.sessions, os.environ).service_call(healthy.call_id) == healthy


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def host(tmp_path: Path, runner: FakeRunner) -> Host:
    return Host(ServiceFolder(tmp_path), runner)


@pytest.mark.parametrize(("preferred", "failure"), [(None, ""), (49152, ""), (49152, "taken"), (49152, "reserved")])
def test_service_checks_if_a_listener_answers_before_binding(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, preferred: int | None, failure: str) -> None:
    # Model Windows allowing a loopback bind even when an ordinary wildcard listener answers.
    listener = MagicMock(spec=socket.socket)
    listener.__enter__.return_value = listener
    listener.getsockname.side_effect = lambda: ("127.0.0.1", listener.bind.call_args.args[0][1] or 49153)
    monkeypatch.setattr(socket, "socket", Mock(return_value=listener))
    connect = Mock(return_value=nullcontext(), side_effect=None if failure == "taken" else ConnectionRefusedError)
    if failure == "reserved":
        listener.bind.side_effect = PermissionError
    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr("legion.host._server.Server.run", Mock())
    open_app = Mock(return_value=nullcontext(Mock()))
    runner = ServerRunner(open_app)
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if preferred is not None:
        path.write_text(f'{{"schemaVersion":1,"agents":[],"service_port":{preferred}}}', encoding="utf-8")
    folder = ServiceFolder(tmp_path)
    result = Host(folder, runner).run(pid=42, version="1.2.3")

    if preferred is None:
        connect.assert_not_called()
    else:
        connect.assert_called_once_with(("127.0.0.1", preferred), timeout=0.5)
    if failure:
        assert result.message == "Port 49152 is taken or blocked, so Legion is not running. Choose another port in Options."
        assert result.message in folder.log.read_text(encoding="utf-8")
        assert result.code == 0  # A login manager must leave it stopped.
        open_app.assert_not_called()
        assert not folder.state.exists()
        assert not folder.address.exists()
    else:
        assert open_app.call_args.args[0].port == (preferred or 49153)
    if failure == "taken":
        listener.bind.assert_not_called()
    else:
        listener.bind.assert_called_once_with(("127.0.0.1", preferred or 0))


def test_host_publishes_private_state_only_when_ready_and_removes_it(tmp_path: Path, host: Host, runner: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    state = tmp_path / ".legion/service/state.json"
    stores = Stores(tmp_path)

    def serve(make_state: Callable[[int], ServiceState], ready: Ready, preferred_port: int | None) -> None:
        assert preferred_port is None
        assert not state.exists()
        publication = make_state(9090)
        ready(publication)
        if os.name != "nt":
            assert stat.S_IMODE(state.stat().st_mode) == 0o600
        shutdowns: list[bool] = []
        with (
            open_test_app(publication, lambda: shutdowns.append(True), stores, None, safe=MissingSafe()) as app,
            TestClient(
                app,
                base_url="http://127.0.0.1:9090",
            ) as client,
        ):
            headers = {"Authorization": host.folder.read().authorization}
            assert client.get("/unknown").status_code == 403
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
            assert client.head("/status", headers=headers).status_code == 405
            assert client.post("/stop", headers=headers).status_code == 204
            assert shutdowns == [True]

            def request_to_door(request: httpx.Request) -> httpx.Response:
                return client.request(request.method, request.url, headers=request.headers)

            status_client = httpx.Client(transport=httpx.MockTransport(request_to_door))
            with monkeypatch.context() as patch:
                patch.setattr(httpx, "Client", Mock(return_value=status_client))
                status = HostClient(host.folder).status()
            assert status.code == 0
            assert "version 1.2.3, PID 42" in status.message

    runner.serve = serve
    result = host.run(pid=42, version="1.2.3")
    assert result.code == 0
    assert not state.exists()
    log = host.folder.log.read_text(encoding="utf-8")
    assert [line.split(" ", 2)[-1] for line in log.splitlines()] == ["Legion service started", "Legion service stopped"]


def test_status_and_stop_ignore_state_without_a_held_lock(tmp_path: Path, host: Host, monkeypatch: pytest.MonkeyPatch) -> None:
    state = tmp_path / ".legion/service/state.json"
    state.parent.mkdir(parents=True)
    host.folder.lock.touch()
    host_client = HostClient(host.folder)
    state.write_text("{}", encoding="utf-8")

    def unexpected_request(_request: httpx.Request) -> httpx.Response:
        raise AssertionError("an unlocked state file should never be contacted")

    client = httpx.Client(transport=httpx.MockTransport(unexpected_request))
    monkeypatch.setattr(httpx, "Client", Mock(return_value=client))
    assert host_client.status().code == 1
    assert host_client.stop().message == "skip: Legion service (already stopped)"
    assert state.exists()


def test_status_and_stop_say_to_try_again_during_start(host: Host) -> None:
    host.folder.path.mkdir(parents=True)
    host_client = HostClient(host.folder)
    with FileLock(host.folder.lock, preserve_lock_file=True):
        for result in (host_client.status(), host_client.stop()):
            assert result.code == 2
            assert result.message == "Legion service is starting. Try again."


def test_status_exits_two_when_interrupted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "argv", ["legion.host", "status"])
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    monkeypatch.setattr(HostClient, "status", Mock(side_effect=KeyboardInterrupt))
    assert main() == 2
    assert capsys.readouterr().out.strip() == "Legion service command was interrupted"


def test_run_succeeds_when_log_cannot_open(host: Host, runner: FakeRunner, monkeypatch: pytest.MonkeyPatch) -> None:
    host.folder.log.mkdir(parents=True)
    parser_log = logging.getLogger("python_multipart.multipart")
    monkeypatch.setattr(parser_log, "disabled", False)

    def serve(make_state: Callable[[int], ServiceState], ready: Ready, _preferred_port: int | None) -> None:
        assert parser_log.disabled
        ready(make_state(9090))
        assert host.folder.state.exists()

    runner.serve = serve
    assert host.run(pid=42, version="1.2.3").code == 0
    assert not parser_log.disabled
    assert not host.folder.state.exists()


@pytest.mark.parametrize(("document", "preferred"), [('{"schemaVersion":1,"agents":[],"service_port":49152}', 49152), ('{"schemaVersion":1,"agents":[],"service_port":1}', None), ("{", None)])
def test_host_runs_with_the_saved_port_or_automatic(host: Host, runner: FakeRunner, document: str, preferred: int | None) -> None:
    path = settings_path(host.folder.home)
    path.parent.mkdir(parents=True)
    path.write_text(document, encoding="utf-8")
    serve = Mock()
    runner.serve = serve
    assert host.run(pid=42, version="1.2.3").code == 0
    assert serve.call_args.args[2] == preferred


@pytest.mark.skipif(os.name != "posix", reason="POSIX service folder permissions")
@pytest.mark.parametrize("mode", [0o720, 0o702])
def test_run_refuses_a_service_folder_writable_by_others(host: Host, mode: int) -> None:
    host.folder.path.mkdir(parents=True)
    host.folder.path.chmod(mode)
    assert host.run(pid=42, version="1.2.3").code == 1
    assert not host.folder.lock.exists()


def test_run_waits_for_a_brief_lock_holder(host: Host) -> None:
    host.folder.path.mkdir(parents=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with FileLock(host.folder.lock, preserve_lock_file=True):
            running = pool.submit(host.run, pid=42, version="1.2.3")
            # Give run time to reject the held lock before releasing it.
            try:
                running.result(timeout=0.2)  # wait-ok: exercise the transient lock hold
            except TimeoutError:
                pass
            else:
                raise AssertionError("run refused while another command briefly held the lock")
        assert running.result(timeout=2).code == 0


def test_door_disables_telemetry_even_when_automatic_setup_is_requested(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FASTAPI_OTEL_AUTO_CONFIGURE", "true")
    now = datetime(2026, 1, 1, tzinfo=UTC)
    state = ServiceState(port=9090, health=Health(pid=42, started_at=now, version="1.2.3"), key=SecretStr("a" * 64))
    stores = Stores(tmp_path)
    with open_test_app(state, lambda: None, stores, None, safe=MissingSafe()) as app:
        assert app is not None

    for signal in ("tracing", "metrics", "logs", "auto_configure"):
        assert app._telemetry.get(signal) is False


def test_container_builds_service_host_for_the_selected_home(tmp_path: Path) -> None:
    with build_container(tmp_path) as container:
        host = container.require(Host)
        assert host is container.require(Host)
        assert host.folder.state == tmp_path / ".legion/service/state.json"
        assert host.folder is container.require(ServiceFolder)
        assert container.require(HostClient).folder is host.folder
