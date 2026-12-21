import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import Mock, call

import httpx
import pytest
from click.testing import CliRunner
from filelock import FileLock
from ps.service import Service, ServiceError, ServiceStatus
from pydantic import SecretStr

from legion.core._home import repo_key
from legion.core._run import RunResult
from legion.core import _service_cli
from legion.cli import main
from legion.host import __main__ as cli
from legion.host import _commands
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
    monkeypatch.setattr(cli, "login_fenced", lambda: False)
    return service


@pytest.fixture(autouse=True)
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> HomePaths:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    return HomePaths(tmp_path)


def command(verb: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", ["legion.host", verb])
    code = cli.main()
    return code, capsys.readouterr().out.strip()


@pytest.fixture
def published_lock(paths: HomePaths) -> FileLock:
    paths.folder.mkdir(parents=True)
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    StateStore(paths).publish(state)
    return FileLock(paths.lock, preserve_lock_file=True)


@pytest.mark.parametrize("created", [True, False])
def test_register_starts_a_stopped_host(login: Mock, created: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.register.return_value = created
    assert command("register", monkeypatch, capsys) == (0, "Legion service registered to start at login")
    assert login.mock_calls == [call.register()]


@pytest.mark.parametrize("verb", ["status", "register", "stop", "unregister"])
@pytest.mark.usefixtures("login")
def test_service_cli_keeps_the_host_result(verb: str, paths: HomePaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    code, message = command(verb, monkeypatch, capsys)
    result = CliRunner().invoke(main, ["--home", str(paths.home), "service", verb])
    assert result.exit_code == code
    assert result.output.strip() == message


def test_login_fence_blocks_register(paths: HomePaths, monkeypatch: pytest.MonkeyPatch) -> None:
    factory = Mock(side_effect=AssertionError("test attempted a real login operation"))
    monkeypatch.setattr(cli, "Service", factory)
    result = CliRunner().invoke(main, ["--home", str(paths.home), "service", "register"])
    assert result.exit_code == 2
    assert "could not be registered" in result.output
    factory.assert_not_called()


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
    ("status", "expected"),
    [
        (ServiceStatus.REGISTERED, _service_cli.CHECK_CURRENT),
        (ServiceStatus.OUTDATED, _service_cli.CHECK_REGISTER),
        (ServiceStatus.NOT_REGISTERED, _service_cli.CHECK_CURRENT),
        (None, _service_cli.CHECK_UNAVAILABLE),
    ],
)
def test_check_only_reads_login_entry_while_host_starts(
    login: Mock, paths: HomePaths, status: ServiceStatus | None, expected: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(_commands, "run_command", lambda *_args, **_kw: RunResult(exit_code=0, output="", error="", timed_out=False))
    if status is None:
        login.status.side_effect = ServiceError("login manager unavailable")
    else:
        login.status.return_value = status
    paths.folder.mkdir(parents=True)
    with FileLock(paths.lock, preserve_lock_file=True):
        assert command("check", monkeypatch, capsys)[0] == expected
    assert not paths.state.exists()
    assert login.mock_calls == [call.status()]


@pytest.mark.parametrize(
    ("verb", "calls", "expected", "unregister_outcome"),
    [
        ("register", [call.status(), call.drain(), call.stop(), call.register()], (0, "Legion service registered to start at login"), True),
        ("stop", [call.drain(), call.stop(), call.status()], (0, "Legion service stopped"), True),
        ("unregister", [call.drain(), call.unregister()], (0, "Legion service removed from login start"), True),
        ("unregister", [call.drain(), call.unregister()], (0, "Legion service stopped (login entry already removed)"), False),
        (
            "unregister",
            [call.drain(), call.unregister()],
            (2, "Legion service stopped but could not be removed from login start"),
            ServiceError("login manager unavailable"),
        ),
    ],
)
def test_login_changes_ask_the_running_host_to_finish(
    login: Mock,
    published_lock: FileLock,
    verb: str,
    calls: list[object],
    expected: tuple[int, str],
    unregister_outcome: bool | ServiceError,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    login.status.return_value = ServiceStatus.OUTDATED
    if verb == "stop":
        login.stop.side_effect = ServiceError("login manager unavailable")
        login.status.side_effect = ServiceError("login manager unavailable")
    if isinstance(unregister_outcome, ServiceError):
        login.unregister.side_effect = unregister_outcome
    else:
        login.unregister.return_value = unregister_outcome
    drained = Mock()
    login.attach_mock(drained, "drain")

    def request_to_host(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.url.path == "/stop"
        drained()
        published_lock.release()
        return httpx.Response(204)

    client = httpx.Client(transport=httpx.MockTransport(request_to_host))
    monkeypatch.setattr(httpx, "Client", Mock(return_value=client))
    with published_lock:
        assert command(verb, monkeypatch, capsys) == expected
    assert login.mock_calls == calls


@pytest.mark.parametrize(
    ("status", "login_message"),
    [
        (
            ServiceStatus.REGISTERED,
            "enabled",
        ),
        (ServiceStatus.NOT_REGISTERED, "disabled"),
        (ServiceStatus.OUTDATED, "outdated"),
        (ServiceError("private path"), "unavailable"),
    ],
)
def test_login_status_keeps_the_host_exit_code(
    login: Mock, paths: HomePaths, status: ServiceStatus | ServiceError, login_message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if isinstance(status, ServiceError):
        login.status.side_effect = status
    else:
        login.status.return_value = status
    if status is ServiceStatus.REGISTERED:
        login_message += f"\nThe service may have been stopped or may have given up after repeated crashes. Run `{_service_cli.register_hint(paths.home)}` to start it again."
    assert command("status", monkeypatch, capsys) == (1, f"Legion service is not running\nStart at login: {login_message}")


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (ServiceStatus.REGISTERED, "skip: Legion service (already stopped, any pending restart is cancelled)"),
        (ServiceStatus.OUTDATED, "skip: Legion service (already stopped, any pending restart is cancelled)"),
        (ServiceStatus.NOT_REGISTERED, "skip: Legion service (already stopped)"),
    ],
)
def test_stop_reports_whether_an_entry_could_restart_the_stopped_host(login: Mock, status: ServiceStatus, message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = status
    assert command("stop", monkeypatch, capsys) == (0, message)
    login.stop.assert_called_once_with()


@pytest.mark.parametrize("verb", ["stop", "unregister"])
def test_shutdown_checks_the_lock_again_after_the_login_manager_returns(login: Mock, paths: HomePaths, verb: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    paths.folder.mkdir(parents=True)
    lock = FileLock(paths.lock, preserve_lock_file=True)
    getattr(login, verb).side_effect = lock.acquire
    try:
        assert command(verb, monkeypatch, capsys) == (2, "Legion service did not stop in time")
    finally:
        lock.release()
    assert login.mock_calls == [getattr(call, verb)()]


def test_unregister_skips_an_absent_login_entry(login: Mock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.unregister.return_value = False
    assert command("unregister", monkeypatch, capsys) == (0, "skip: Legion service login entry (already removed)")


def test_stop_reports_a_login_failure_with_a_registered_entry(login: Mock, paths: HomePaths, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = ServiceStatus.REGISTERED
    login.stop.side_effect = ServiceError(str(paths.home))
    assert command("stop", monkeypatch, capsys) == (2, "Legion service login stop could not be confirmed")


@pytest.mark.parametrize(
    ("verb", "login_fails", "expected", "calls"),
    [
        ("stop", False, (0, "Legion service stopped"), [call.stop()]),
        ("stop", True, (2, "Legion service login stop could not be confirmed"), [call.stop()]),
        ("register", True, (2, "Legion service login stop could not be confirmed"), [call.status(), call.stop()]),
    ],
)
def test_commands_handle_an_unresponsive_host(
    login: Mock,
    published_lock: FileLock,
    verb: str,
    login_fails: bool,
    expected: tuple[int, str],
    calls: list[object],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    login.status.return_value = ServiceStatus.OUTDATED
    login.stop.side_effect = ServiceError("login manager unavailable") if login_fails else published_lock.release
    with published_lock:
        assert command(verb, monkeypatch, capsys) == expected
    assert login.mock_calls == calls


@pytest.mark.parametrize(
    ("verb", "error", "message"),
    [
        ("register", ServiceError("login manager unavailable"), "Legion service could not be registered to start at login"),
        ("register", ValueError("Task Scheduler expands % in a command"), "The login manager cannot store the Legion service command. Check the home and Python paths."),
        ("unregister", ServiceError("login manager unavailable"), "Legion service could not be removed from login start"),
        ("unregister", ValueError("Task Scheduler expands % in a command"), "Legion service could not be removed from login start"),
    ],
)
def test_login_commands_report_library_errors(login: Mock, verb: str, error: Exception, message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    if isinstance(error, ValueError):
        cast(Mock, cli.Service).side_effect = error
    else:
        getattr(login, verb).side_effect = error
    assert command(verb, monkeypatch, capsys) == (2, message)


@pytest.mark.parametrize("verb", ["status", "stop", "register", "unregister"])
def test_service_command_os_error_exits_two(login: Mock, verb: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    getattr(login, verb).side_effect = OSError("login manager unavailable")
    assert command(verb, monkeypatch, capsys) == (2, "Legion service command is unavailable")
