import json
import socket
import sys
from contextlib import nullcontext
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call

import httpx
import pytest
from click.testing import CliRunner
from ps.di import DI, Priority
from filelock import FileLock
from ps.service import Service, ServiceError, ServiceStatus
from pydantic import SecretStr

from legion.core._home import repo_key, settings_path
from legion.core import _service_contract
from legion.cli import main
from legion.cli import _options_page
from legion.cli._finished_letters_option import FinishedLettersOption
from legion.cli._options_page import OptionsPage, Page
from legion.host import __main__ as cli
from legion.host import _container
from legion.host._health import Health
from legion.host._host_client import HostClient
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from waiting import eventually


@pytest.fixture
def login(monkeypatch: pytest.MonkeyPatch) -> Mock:
    service = Mock(spec=Service)
    service.status.return_value = ServiceStatus.NOT_REGISTERED
    service.register.return_value = True
    service.unregister.return_value = True
    build_container = _container.build_container

    def with_fake_login(home: Path) -> DI:
        container = build_container(home)
        container.register(Service, priority=Priority.HIGH).factory(lambda: service)
        return container

    monkeypatch.setattr(_container, "build_container", with_fake_login)
    return service


@pytest.fixture(autouse=True)
def paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ServiceFolder:
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    return ServiceFolder(tmp_path)


def command(verb: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    monkeypatch.setattr(sys, "argv", ["legion.host", verb])
    code = cli.main()
    return code, capsys.readouterr().out.strip()


@pytest.fixture
def published_lock(paths: ServiceFolder) -> FileLock:
    paths.path.mkdir(parents=True)
    state = ServiceState(port=9090, health=Health(pid=42, started_at=datetime.now(UTC), version="1.2.3"), key=SecretStr("a" * 64))
    paths.publish(state)
    return FileLock(paths.lock, preserve_lock_file=True)


@pytest.mark.parametrize("created", [True, False])
def test_register_starts_a_stopped_host(login: Mock, created: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.register.return_value = created
    assert command("register", monkeypatch, capsys) == (0, "Legion service registered to start at login")
    assert login.mock_calls == [call.status(), call.register()]


def test_register_starts_a_registered_host_when_the_lock_has_no_state(login: Mock, paths: ServiceFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = ServiceStatus.REGISTERED
    login.register.return_value = False
    paths.path.mkdir(parents=True)
    with FileLock(paths.lock, preserve_lock_file=True):
        assert command("register", monkeypatch, capsys) == (0, "Legion service registered to start at login")
    assert login.mock_calls == [call.status(), call.register()]


def test_port_change_stops_before_reporting_a_taken_port_then_automatic_starts(
    login: Mock, paths: ServiceFolder, published_lock: FileLock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    page = OptionsPage(paths.home, [], Mock(spec=FinishedLettersOption), color=False)
    monkeypatch.setattr(Page, "read", Mock(side_effect=["49152", ""]))
    monkeypatch.setattr(Page, "watch", lambda _page, done, **_kwargs: done())
    login.status.return_value = ServiceStatus.REGISTERED
    login.stop.side_effect = published_lock.release
    monkeypatch.setattr(socket, "create_connection", Mock(return_value=nullcontext()))
    error = "Port 49152 is taken or blocked, so Legion is not running. Choose another port in Options."

    with published_lock:
        assert page.change_port() == error
        assert not paths.held()
        login.stop.assert_called_once()
        login.register.assert_called_once()
    assert command("register", monkeypatch, capsys) == (_service_contract.COMMAND_FAILED, error)
    assert command("status", monkeypatch, capsys) == (1, f"{error}\nStart at login: enabled")

    login.register.side_effect = published_lock.acquire
    monkeypatch.setattr(HostClient, "health", lambda client: client.folder.read().health)
    try:
        assert page.change_port() == "Legion restarted on port 9090."
        assert login.register.call_count == 3
    finally:
        published_lock.release()


def test_register_keeps_a_login_entry_for_options_when_the_saved_port_is_taken(
    login: Mock, paths: ServiceFolder, published_lock: FileLock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = settings_path(paths.home)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"schemaVersion":1,"agents":[],"service_port":49152}', encoding="utf-8")

    def answer_while_probing(*_args: object, **_kwargs: object) -> nullcontext[None]:
        assert paths.held()
        return nullcontext()

    connect = Mock(side_effect=answer_while_probing)
    monkeypatch.setattr(socket, "create_connection", connect)

    def install_entry() -> None:
        login.status.return_value = ServiceStatus.REGISTERED

    login.register.side_effect = install_entry
    error = "Port 49152 is taken or blocked, so Legion is not running. Choose another port in Options."
    assert command("register", monkeypatch, capsys) == (_service_contract.COMMAND_FAILED, error)
    login.register.assert_called_once()
    assert not paths.held()

    connect.side_effect = ConnectionRefusedError
    monkeypatch.setattr(socket, "socket", Mock(return_value=nullcontext(Mock())))
    monkeypatch.setattr(Page, "read", Mock(return_value="9090"))
    monkeypatch.setattr(Page, "watch", lambda _page, done, **_kwargs: done())
    monkeypatch.setattr(HostClient, "health", lambda client: client.folder.read().health)
    login.register.side_effect = published_lock.acquire
    try:
        assert OptionsPage(paths.home, [], Mock(spec=FinishedLettersOption), color=False).change_port() == "Legion restarted on port 9090."
        assert paths.held()
        assert login.register.call_count == 2
    finally:
        published_lock.release()


@pytest.mark.parametrize("registered", [False, True])
def test_port_change_reports_manual_restart_or_unconfirmed_start(login: Mock, paths: ServiceFolder, monkeypatch: pytest.MonkeyPatch, registered: bool) -> None:
    if registered:
        login.status.return_value = ServiceStatus.REGISTERED
    monkeypatch.setattr(_options_page, "monotonic", Mock(side_effect=[0, 1, 6]))
    monkeypatch.setattr(Page, "read", Mock(return_value=""))
    monkeypatch.setattr(Page, "watch", lambda _page, done, **_kwargs: eventually(done, "Options to reach its confirmation deadline"))
    result = OptionsPage(paths.home, [], Mock(spec=FinishedLettersOption), color=False).change_port()
    if registered:
        assert result == "The port was saved, but Legion couldn't confirm the change. Check service status."
        login.register.assert_called_once()
    else:
        assert result == _service_contract.MANUAL_RESTART
        login.stop.assert_not_called()
        login.register.assert_not_called()


@pytest.mark.usefixtures("login")
def test_service_cli_keeps_the_host_result(paths: ServiceFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    code, message = command("status", monkeypatch, capsys)
    result = CliRunner().invoke(main, ["--home", str(paths.home), "service", "status"])
    assert result.exit_code == code
    assert result.output.strip() == message


def test_login_fence_blocks_register(paths: ServiceFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    factory = Mock(side_effect=AssertionError("test attempted a real login operation"))
    monkeypatch.setattr(_container, "Service", factory)
    result = CliRunner().invoke(main, ["--home", str(paths.home), "service", "register"])
    assert result.exit_code == 11
    assert "could not be registered" in result.output
    factory.assert_not_called()


def test_register_reports_unavailable_login_manager(login: Mock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.side_effect = ServiceError("login session unavailable")
    assert command("register", monkeypatch, capsys) == (11, "Legion service could not be registered to start at login")
    login.register.assert_not_called()


def test_container_defines_the_login_entry_for_the_selected_home(paths: ServiceFolder, monkeypatch: pytest.MonkeyPatch) -> None:
    factory = Mock(spec=Service)
    monkeypatch.setattr(_container, "Service", factory)
    monkeypatch.setattr(_container, "login_fenced", lambda: False)
    with _container.build_container(paths.home) as container:
        assert container.require(factory) is factory.return_value
    name, command, description = factory.call_args.args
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
    login: Mock, published_lock: FileLock, status: ServiceStatus, code: int, message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    login.status.return_value = status
    health = Health(pid=42, started_at=datetime.now(UTC), version=version("legion"))

    def answer(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/status"
        return httpx.Response(200, json=health.model_dump(mode="json"))

    client = httpx.Client(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(httpx, "Client", Mock(return_value=client))
    with published_lock:
        assert command("register", monkeypatch, capsys) == (code, message)
    assert login.mock_calls == [call.status()]


@pytest.mark.parametrize("installed", [False, True])
def test_register_restarts_an_older_service_and_clears_status(
    login: Mock, paths: ServiceFolder, published_lock: FileLock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], installed: bool
) -> None:
    if installed:
        (paths.home / "uv-receipt.toml").touch()
    monkeypatch.setattr(_service_contract, "sys", SimpleNamespace(prefix=str(paths.home)))
    monkeypatch.setenv("PATH", str(paths.home))
    login.status.return_value = ServiceStatus.REGISTERED
    login.stop.side_effect = published_lock.release
    health = Health(pid=42, started_at=datetime.now(UTC), version="0.1.0", post_available=True, channels=[])
    monkeypatch.setattr(HostClient, "health", lambda _: health)

    def start() -> None:
        nonlocal health
        health = health.model_copy(update={"version": version("legion")})

    login.register.side_effect = start
    args = ["--home", str(paths.home), "status", "--json"]
    with published_lock:
        before = CliRunner().invoke(main, args)
        assert before.exit_code == 0, before.output
        issues = json.loads(before.output)["data"]["issues"]
        if installed:
            [issue] = issues
            assert issue["code"] == "service.outdated"
            assert command("register", monkeypatch, capsys) == (0, "Legion service registered to start at login")
            login.stop.assert_called_once()
            login.register.assert_called_once()
        else:
            assert issues == []
            assert command("register", monkeypatch, capsys) == (0, "skip: Legion service login entry (already registered)")
            login.stop.assert_not_called()
            login.register.assert_not_called()
    after = CliRunner().invoke(main, args)
    assert after.exit_code == 0, after.output
    assert json.loads(after.output)["data"]["issues"] == []


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (ServiceStatus.REGISTERED, _service_contract.CHECK_CURRENT),
        (ServiceStatus.OUTDATED, _service_contract.CHECK_REGISTER),
        (ServiceStatus.NOT_REGISTERED, _service_contract.CHECK_CURRENT),
        (None, _service_contract.CHECK_UNAVAILABLE),
    ],
)
def test_check_only_reads_login_entry_while_host_starts(
    login: Mock, paths: ServiceFolder, status: ServiceStatus | None, expected: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if status is None:
        login.status.side_effect = ServiceError("login manager unavailable")
    else:
        login.status.return_value = status
    paths.path.mkdir(parents=True)
    with FileLock(paths.lock, preserve_lock_file=True):
        assert command("check", monkeypatch, capsys)[0] == expected
    assert not paths.state.exists()
    assert login.mock_calls == [call.status()]


@pytest.mark.parametrize(
    ("verb", "calls", "expected", "unregister_outcome"),
    [
        ("register", [call.status(), call.stop(), call.register()], (0, "Legion service registered to start at login"), True),
        ("unregister", [call.status(), call.unregister()], (0, "Legion service removed from login start"), True),
        (
            "unregister",
            [call.status(), call.unregister()],
            (2, "Legion service stopped but could not be removed from login start"),
            ServiceError("login manager unavailable"),
        ),
    ],
)
def test_login_changes_use_only_the_manager(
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
    login.stop.side_effect = published_lock.release

    def unregister() -> bool:
        published_lock.release()
        if isinstance(unregister_outcome, ServiceError):
            raise unregister_outcome
        return unregister_outcome

    login.unregister.side_effect = unregister
    request = Mock(side_effect=AssertionError("managed shutdown sent an HTTP request"))
    client = httpx.Client(transport=httpx.MockTransport(request))
    monkeypatch.setattr(httpx, "Client", Mock(return_value=client))
    with published_lock:
        assert command(verb, monkeypatch, capsys) == expected
    assert login.mock_calls == calls
    request.assert_not_called()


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
    login: Mock, paths: ServiceFolder, status: ServiceStatus | ServiceError, login_message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if isinstance(status, ServiceError):
        login.status.side_effect = status
    else:
        login.status.return_value = status
    if status is ServiceStatus.REGISTERED:
        login_message += f"\nThe service may have been stopped or may have given up after repeated crashes. Run `{_service_contract.register_hint(paths.home)}` to start it again."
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
    assert login.mock_calls == ([call.status()] if status is ServiceStatus.NOT_REGISTERED else [call.status(), call.stop()])


@pytest.mark.parametrize("verb", ["stop", "unregister"])
def test_shutdown_checks_the_lock_again_after_the_login_manager_returns(login: Mock, paths: ServiceFolder, verb: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = ServiceStatus.REGISTERED
    paths.path.mkdir(parents=True)
    lock = FileLock(paths.lock, preserve_lock_file=True)
    getattr(login, verb).side_effect = lock.acquire
    try:
        assert command(verb, monkeypatch, capsys) == (2, "Legion service did not stop in time")
    finally:
        lock.release()
    assert login.mock_calls == [call.status(), getattr(call, verb)()]


def test_unregister_skips_an_absent_login_entry(login: Mock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    assert command("unregister", monkeypatch, capsys) == (0, "skip: Legion service login entry (already removed)")
    assert login.mock_calls == [call.status()]


def test_stop_reports_a_login_failure_with_a_registered_entry(login: Mock, paths: ServiceFolder, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = ServiceStatus.REGISTERED
    login.stop.side_effect = ServiceError(str(paths.home))
    assert command("stop", monkeypatch, capsys) == (2, "Legion service login stop could not be confirmed")


def test_managed_stop_uses_only_the_login_manager(login: Mock, published_lock: FileLock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = ServiceStatus.REGISTERED
    login.stop.side_effect = published_lock.release
    request = Mock(side_effect=AssertionError("managed stop sent an HTTP request"))
    client = httpx.Client(transport=httpx.MockTransport(request))
    monkeypatch.setattr(httpx, "Client", Mock(return_value=client))
    with published_lock:
        assert command("stop", monkeypatch, capsys) == (0, "Legion service stopped")
    request.assert_not_called()


@pytest.mark.parametrize(
    ("verb", "message"),
    [
        ("stop", "Legion service stopped"),
        ("unregister", "Legion service stopped (login entry already removed)"),
    ],
)
def test_terminal_host_with_no_login_entry_stops_over_http(
    login: Mock, paths: ServiceFolder, published_lock: FileLock, verb: str, message: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def request_to_host(request: httpx.Request) -> httpx.Response:
        assert login.mock_calls == [call.status()]
        assert request.method == "POST"
        assert request.url.path == "/stop"
        assert request.headers["Authorization"] == paths.read().authorization
        published_lock.release()
        return httpx.Response(204)

    client = httpx.Client(transport=httpx.MockTransport(request_to_host))
    monkeypatch.setattr(httpx, "Client", Mock(return_value=client))
    with published_lock:
        assert command(verb, monkeypatch, capsys) == (0, message)


@pytest.mark.parametrize("verb", ["stop", "unregister", "register"])
def test_login_manager_success_with_the_lock_still_held_fails_without_http(
    login: Mock, published_lock: FileLock, verb: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    login.status.return_value = ServiceStatus.OUTDATED
    client = Mock(side_effect=AssertionError("login entry shutdown must use the manager"))
    monkeypatch.setattr(httpx, "Client", client)
    with published_lock:
        assert command(verb, monkeypatch, capsys) == (2, "Legion service did not stop in time")
    assert login.mock_calls == [call.status(), call.unregister() if verb == "unregister" else call.stop()]
    client.assert_not_called()


@pytest.mark.parametrize(
    ("verb", "login_fails", "expected", "calls"),
    [
        ("stop", False, (0, "Legion service stopped"), [call.status(), call.stop()]),
        ("stop", True, (2, "Legion service login stop could not be confirmed"), [call.status(), call.stop()]),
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
    login.status.return_value = ServiceStatus.REGISTERED
    getattr(login, verb).side_effect = error
    assert command(verb, monkeypatch, capsys) == (2, message)


@pytest.mark.parametrize("verb", ["status", "stop", "register", "unregister"])
def test_service_command_os_error_exits_two(login: Mock, verb: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = ServiceStatus.REGISTERED
    getattr(login, verb).side_effect = OSError("login manager unavailable")
    assert command(verb, monkeypatch, capsys) == (2, "Legion service command is unavailable")


def test_stop_exits_two_when_interrupted(login: Mock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    login.status.return_value = ServiceStatus.REGISTERED
    login.stop.side_effect = KeyboardInterrupt
    assert command("stop", monkeypatch, capsys) == (2, "Legion service command was interrupted")
