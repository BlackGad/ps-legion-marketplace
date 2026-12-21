import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import Mock, call

import httpx
import pytest
from filelock import FileLock
from ps.service import Service, ServiceError, ServiceStatus
from pydantic import SecretStr

from legion.core._home import repo_key
from legion.host import __main__ as cli
from legion.host._host import (
    Health,
    HomePaths,
    ServiceState,
    StateStore,
)


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch) -> Mock:
    service = Mock(spec=Service)
    service.status.return_value = ServiceStatus.NOT_REGISTERED
    service.register.return_value = True
    service.unregister.return_value = True
    monkeypatch.setattr(cli, "Service", Mock(return_value=service), raising=False)
    return service


@pytest.fixture(autouse=True)
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HomePaths:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    return HomePaths(tmp_path)


def command(verb: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", ["legion.host", verb])
    code = cli.main()
    return code, capsys.readouterr().out.strip()


@pytest.mark.parametrize("created", [True, False])
def test_register_starts_a_stopped_host(login: Mock, created: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.register.return_value = created
    assert command("register", monkeypatch, capsys) == (0, "Legion service registered to start at login")
    assert login.mock_calls == [call.register()]


def test_container_defines_the_login_entry_for_the_selected_home(login: Mock, paths: HomePaths) -> None:
    with cli.build_container(paths.home) as container:
        assert container.require(cli.Service) is login
    name, command, description = cast(Mock, cli.Service).call_args.args
    assert name == f"org.legion.host.{repo_key(paths.home).rsplit('-', 1)[-1]}"
    assert command == [sys.executable, "-m", "legion.host", "run", "--home", str(paths.home)]
    assert description == "Legion service at login"


@pytest.mark.parametrize(
    ("status", "code", "message"),
    [
        (ServiceStatus.REGISTERED, 0, "skip: Legion service login entry (already registered)"),
        (ServiceStatus.NOT_REGISTERED, 2, "Stop the running Legion service before registering login start"),
    ],
)
def test_register_leaves_a_running_host_alone(
    login: Mock, paths: HomePaths, status: ServiceStatus, code: int, message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    login.status.return_value = status
    paths.folder.mkdir(parents=True)
    with FileLock(paths.lock, preserve_lock_file=True):
        assert command("register", monkeypatch, capsys) == (code, message)
    assert login.mock_calls == [call.status()]


@pytest.mark.parametrize(
    ("verb", "calls", "message"),
    [
        ("register", [call.status(), call.drain(), call.stop(), call.register()], "Legion service registered to start at login"),
        ("stop", [call.drain(), call.stop(), call.status()], "Legion service stopped"),
        ("unregister", [call.drain(), call.unregister()], "Legion service removed from login start"),
    ],
)
def test_login_changes_ask_the_running_host_to_finish(
    login: Mock, paths: HomePaths, verb: str, calls: list[object], message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    paths.folder.mkdir(parents=True)
    lock = FileLock(paths.lock, preserve_lock_file=True)
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    StateStore(paths).publish(state)
    login.status.return_value = ServiceStatus.OUTDATED
    if verb == "stop":
        login.stop.side_effect = ServiceError("login manager unavailable")
        login.status.side_effect = ServiceError("login manager unavailable")
    drained = Mock()
    login.attach_mock(drained, "drain")

    def request_to_host(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/stop"
        drained()
        lock.release()
        return httpx.Response(204)

    client = httpx.Client(transport=httpx.MockTransport(request_to_host))
    monkeypatch.setattr(httpx, "Client", Mock(return_value=client))
    with lock:
        assert command(verb, monkeypatch, capsys) == (0, message)
    assert login.mock_calls == calls


@pytest.mark.parametrize(
    ("status", "login_message"),
    [
        (
            ServiceStatus.REGISTERED,
            "enabled\nThe service may have been stopped or may have given up after repeated crashes. Run 'python -m legion.host register' to start it again.",
        ),
        (ServiceStatus.NOT_REGISTERED, "disabled"),
        (ServiceStatus.OUTDATED, "outdated"),
        (ServiceError("private path"), "unavailable"),
    ],
)
def test_login_status_keeps_the_host_exit_code(login: Mock, status: ServiceStatus | ServiceError, login_message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    if isinstance(status, ServiceError):
        login.status.side_effect = status
    else:
        login.status.return_value = status
    assert command("status", monkeypatch, capsys) == (1, f"Legion service is not running\nStart at login: {login_message}")


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (ServiceStatus.REGISTERED, "Legion service is stopped and any pending restart has been cancelled."),
        (ServiceStatus.OUTDATED, "Legion service is stopped and any pending restart has been cancelled."),
        (ServiceStatus.NOT_REGISTERED, "skip: Legion service (already stopped)"),
    ],
)
def test_stop_reports_whether_an_entry_could_restart_the_stopped_host(login: Mock, status: ServiceStatus, message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = status
    assert command("stop", monkeypatch, capsys) == (0, message)
    login.stop.assert_called_once_with()


def test_stop_checks_the_lock_again_after_cancelling_login_restart(login: Mock, paths: HomePaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    paths.folder.mkdir(parents=True)
    lock = FileLock(paths.lock, preserve_lock_file=True)
    login.stop.side_effect = lock.acquire
    try:
        assert command("stop", monkeypatch, capsys) == (2, "Legion service did not stop in time")
    finally:
        lock.release()
    assert login.mock_calls == [call.stop()]


def test_unregister_skips_an_absent_login_entry(login: Mock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.unregister.return_value = False
    assert command("unregister", monkeypatch, capsys) == (0, "skip: Legion service login entry (already removed)")


def test_stop_reports_a_login_failure_with_a_registered_entry(login: Mock, paths: HomePaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = ServiceStatus.REGISTERED
    login.stop.side_effect = ServiceError(str(paths.home))
    assert command("stop", monkeypatch, capsys) == (2, "Legion service login stop could not be confirmed")
