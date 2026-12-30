import json
import socket
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import datetime, time, timedelta
from importlib.metadata import version
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace
from typing import cast
from unittest.mock import Mock

import click
import httpx
import pytest
from cli_runner import terminal
from container_fakes import Containers
from click.testing import CliRunner
from filelock import FileLock
from legion.cli import main
from legion.cli._channel_page import ChannelPage
from legion.cli._page_builders import _open_status
from legion.cli._status_commands import run_page_command
from legion.cli._status_page import StatusPage
from legion.core import _service_contract
from legion.core._home import settings_path
from legion.core._run import RunResult
from legion.reports._report import Reading
from legion.reports._status import StatusReport
from legion.host import _container
from legion.host._health import Health
from legion.host._host_client import HostClient
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.services.dispatch import _contained
from legion.services.installation import _tool_install, _user_path, _uv_tool
from legion.services.post.channels import Capabilities, Channel
from legion.services.status._models import StatusReport as StatusData
from legion.services.stores import Stores
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from post_fixtures import open_test_post, set_test_channel
from ps.di import DI, Priority
from ps.service import Service, ServiceStatus
from pydantic import SecretStr
from waiting import eventually
from vt_screen import shown


def test_status_json_reports_only_legion_health(tmp_path: Path) -> None:
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert set(data) == {"legion", "accounts", "channels", "containers", "workers", "issues", "proofs"}
    assert data["accounts"] == data["workers"] == []
    assert data["channels"] == []
    assert data["containers"] is None
    assert not tmp_path.joinpath(".legion").exists()


def test_stopped_service_without_login_start_is_not_a_problem(tmp_path: Path) -> None:
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status"])
    assert result.exit_code == 0, result.output
    assert "Not available here" in result.output
    assert "problem" not in result.output


@pytest.mark.usefixtures("login_available")
def test_status_lists_configured_channels_as_unknown_when_stopped(tmp_path: Path) -> None:
    caps = Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"}))
    with open_test_post(tmp_path, session_exists=lambda _: False) as post:
        set_test_channel(post, Channel(id="lantern", name="Lantern", mode="simple", own_program=True, capabilities=caps))
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["channels"] == [{"id": "lantern", "name": "Lantern", "kind": "own-program", "state": "Unknown"}]
    assert [issue["code"] for issue in data["issues"]] == ["service.stopped"]


@pytest.mark.parametrize("worker", ["local", "container", "container:quill"])
def test_status_checks_the_engine_once_only_for_container_accounts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, worker: str) -> None:
    engine = Containers(tmp_path / "fixture-engine")
    engine.on_path(monkeypatch)
    monkeypatch.setenv("DOCKER_CONFIG", str(tmp_path / "engine-config"))
    monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    write_configuration(tmp_path, worker_os="linux")
    settings = tmp_path / ".legion/configuration/personalisation.json"
    data = json.loads(settings.read_bytes())
    data["agents"][0]["worker"] = worker
    settings.write_text(json.dumps(data), encoding="utf-8")
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    if worker == "local":
        assert data["containers"] is None
        assert engine.calls() == []
        return
    assert data["containers"] == {"state": "running"}
    assert result.stderr == ""
    [call] = engine.calls()
    assert "info" in call
    (engine.state / "offline").touch()
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["containers"] == {"state": "not available"}
    [issue] = [issue for issue in data["issues"] if issue["code"] == "container.engine_unavailable"]
    assert issue["fix"] == {"command": None, "needs_person": True}
    assert issue["message"] == "Check that Docker is running and this login can access its socket."
    [_, call] = engine.calls()
    assert "info" in call


@pytest.mark.parametrize(
    ("problem", "state", "message", "commands"),
    [
        ("missing", "Not available", "Contained members need docker on PATH; ask the owner to install it.", []),
        ("context", "Not available", "The container engine did not answer in time.", ["context"]),
        ("info", "Not available", "The container engine did not answer in time.", ["context", "info"]),
        ("windows", "Not available", "Docker is running Windows containers; switch Docker Desktop to Linux containers.", ["context", "info"]),
        ("uncertain", "Not available", "Check that Docker is running and this login can access its socket.", ["context", "info"]),
        ("stopped", "Not running", "Start Docker to make the container engine available.", ["context", "info"]),
    ],
)
def test_status_text_shows_one_engine_message_and_reports_progress(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, problem: str, state: str, message: str, commands: list[str]) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setattr(_contained, "find_command", lambda _: None if problem == "missing" else tmp_path / "docker")
    write_configuration(tmp_path, worker_os="linux")
    settings = tmp_path / ".legion/configuration/personalisation.json"
    data = json.loads(settings.read_bytes())
    data["agents"][0]["worker"] = "container"
    settings.write_text(json.dumps(data), encoding="utf-8")
    calls = []

    def run(_program: str, args: list[str], timeout: int, *_: object) -> RunResult:
        command = args[2] if args[0] == "--host" else args[0]
        calls.append((command, timeout))
        if command == problem:
            return RunResult(exit_code=1, output="", error="", timed_out=True)
        if command == "context":
            return RunResult(exit_code=0, output="unix:///var/run/docker.sock", error="", timed_out=False)
        if problem == "windows":
            return RunResult(exit_code=0, output="windows amd64 fixture-engine", error="", timed_out=False)
        error = "This error may indicate that the Docker daemon is not running" if problem == "uncertain" else "The Docker daemon is not running"
        return RunResult(exit_code=1, output="", error=error, timed_out=False)

    monkeypatch.setattr(_contained, "run_command", run)
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--no-color"])
    assert result.exit_code == 0, result.output
    assert result.stderr == "Checking the container engine...\n"
    assert any("Engine" in line and state in line for line in result.stdout.splitlines())
    assert message in result.stdout
    assert "Start the container engine and check" not in result.stdout
    assert calls == [(command, 3) for command in commands]


def test_codex_without_a_login_file_has_unknown_signin(tmp_path: Path) -> None:
    write_configuration(tmp_path, worker_os="linux")
    config = tmp_path / ".legion/agents/codex-a/config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('cli_auth_credentials_store = "keyring"\n', encoding="utf-8")
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["accounts"][0]["login_file_present"] is None
    assert not any(issue["code"] == "account.signed_out" for issue in data["issues"])


def write_configuration(home: Path, *, worker_os: str | None = None, worker_version: str | None = None, tool: str = "codex") -> None:
    worker = {"id": "build-box", "identity": "a" * 32}
    if worker_os is not None:
        worker["os"] = worker_os
    if worker_version is not None:
        worker["version"] = worker_version
    settings = home / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "knowledgeEnabled": False,
                "agents": [
                    {"id": f"{tool}-a", "tool": tool, "configDir": f"~/.legion/agents/{tool}-a"},
                    {"id": "claude-remote", "tool": "claude", "worker": "ssh:build-box"},
                ],
                "workers": [worker],
            }
        ),
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("host_version", "worker_version", "state"),
    [
        ("0.55.0", None, "Unknown"),
        ("0.55.0", "0.54.0", "Older version"),
        ("0.10.0", "0.9.0", "Older version"),
        ("0.55.0", "0.55.0", "Ready"),
        ("0.55.0", "0.56.0", "Ready"),
        ("0.55.0", "0.54.0+main", "Ready"),
        ("0.55.0.dev1", "0.54.0", "Ready"),
    ],
)
def test_status_uses_recorded_versions_and_compares_releases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host_version: str, worker_version: str | None, state: str) -> None:
    write_configuration(tmp_path, worker_os="linux", worker_version=worker_version)
    monkeypatch.setattr("legion.services.status._legion.version", lambda _package: host_version)
    report = StatusReport(Stores(tmp_path)).read().data
    [worker] = report.workers
    remote = next(account for account in report.accounts if account.id == "claude-remote")
    assert worker.legion_version == remote.legion_version == worker_version
    assert remote.login_file_present is None
    if state == "Older version":
        [issue] = report.issues
        assert issue.code == "worker.needs_deploy"
        assert issue.fix is not None
        assert issue.fix.command == f"legion --home '{tmp_path}' remote deploy build-box"
    else:
        assert report.issues == []
    text = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--width", "240"])
    assert text.exit_code == 0, text.output
    assert any("build-box" in line and "Linux" in line and line.rstrip().endswith(state) for line in text.output.splitlines())


def running(_host: HostClient) -> Health:
    yesterday = datetime.now().date() - timedelta(days=1)
    return Health(pid=1, started_at=datetime.combine(yesterday, time(8, 12)).astimezone(), version=version("legion"), post_available=True, channels=[])


@pytest.mark.parametrize("installed", [False, True])
@pytest.mark.usefixtures("login_available")
def test_status_offers_to_restart_an_older_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed: bool) -> None:
    if installed:
        (tmp_path / "uv-receipt.toml").touch()
    monkeypatch.setattr(_service_contract, "sys", SimpleNamespace(prefix=str(tmp_path)))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(HostClient, "health", lambda client: running(client).model_copy(update={"version": "0.1.0"}))
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    issues = json.loads(result.output)["data"]["issues"]
    if not installed:
        assert issues == []
        return
    [issue] = issues
    assert issue["code"] == "service.outdated"
    assert issue["fix"]["command"].endswith(" service register")
    commands = []
    output = select_issue(StatusPage(StatusReport(Stores(tmp_path)), commands.append, color=False), monkeypatch, answers="y\n")
    assert "Older version" in output
    assert "Restart" in output
    assert commands == [["service", "register"]]


def test_status_explains_manual_restart_when_login_start_is_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "uv-receipt.toml").touch()
    monkeypatch.setattr(_service_contract, "sys", SimpleNamespace(prefix=str(tmp_path)))
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setattr(HostClient, "health", lambda client: running(client).model_copy(update={"version": "0.1.0"}))
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    [issue] = json.loads(result.output)["data"]["issues"]
    assert issue["code"] == "service.outdated"
    assert issue["fix"]["command"] is None
    assert "Stop the Legion service in its terminal" in issue["message"]
    registration = CliRunner().invoke(main, ["--home", str(tmp_path), "service", "register"])
    assert registration.exit_code == 11
    assert "Stop the Legion service in its terminal" in registration.output


@pytest.mark.parametrize("system", ["win32", "linux", "darwin"])
@pytest.mark.parametrize("saved", [False, True])
def test_status_checks_the_path_for_new_terminals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, saved: bool, system: str) -> None:
    tool_bin = tmp_path / "tool-bin"
    (tmp_path / "uv-receipt.toml").touch()
    monkeypatch.setattr(_service_contract, "sys", SimpleNamespace(prefix=str(tmp_path)))
    monkeypatch.setattr(_uv_tool, "sys", SimpleNamespace(platform=system))
    monkeypatch.setattr(_user_path, "persistent_folders", lambda: [str(tool_bin)] if saved else [])
    monkeypatch.setattr(_uv_tool.shutil, "which", lambda name: "fake-uv" if name == "uv" else None)
    monkeypatch.setattr(_uv_tool, "run_command", lambda *_: RunResult(exit_code=0, output=str(tool_bin), error="", timed_out=False))
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    issues = json.loads(result.output)["data"]["issues"]
    if saved or system != "win32":
        assert issues == []
        return
    [issue] = issues
    assert issue["code"] == "command.not_on_path"
    assert issue["fix"]["command"].endswith(" install")
    commands = []
    output = read_status_screen(StatusPage(StatusReport(Stores(tmp_path)), commands.append, color=False), monkeypatch, key="\r")
    assert "New terminals cannot find the Legion command." in output
    assert "Repair" in output
    assert commands == [["install"]]


def test_status_check_again_retries_retired_settings_repair(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / ".legion/configuration/personalisation.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"schemaVersion":1,"channels":[],"agents":[]}', encoding="utf-8")
    page = StatusPage(StatusReport(Stores(tmp_path)), lambda _: pytest.fail("expected a home repair"), color=False)
    output = select_issue(page, monkeypatch)
    assert "An old setting is still in the file" in output
    assert "Check again" in output
    assert "channels" not in json.loads(path.read_bytes())
    assert page.report.read().data.issues == []


@pytest.mark.parametrize(
    ("document", "explanation"),
    [
        ('{"schemaVersion":99,"agents":[]}', "Update Legion"),
        ('{"schemaVersion":1,"agents":[{"id":"codex-a","tool":"codex","worker":"ssh:missing"}]}', "uses an unknown worker"),
    ],
)
def test_status_shows_manual_settings_explanation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, document: str, explanation: str) -> None:
    path = tmp_path / ".legion/configuration/personalisation.json"
    path.parent.mkdir(parents=True)
    path.write_text(document, encoding="utf-8")
    page = StatusPage(StatusReport(Stores(tmp_path)), lambda _: pytest.fail("no repair expected"), color=False)
    output = read_status_screen(page, monkeypatch, columns=160)
    assert explanation in output
    assert "Damaged" not in output
    assert "Repair" not in output
    assert path.read_text(encoding="utf-8") == document


def test_status_install_keeps_no_color(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    invoke = Mock(return_value=0)
    monkeypatch.setattr(main, "main", invoke)
    monkeypatch.setattr(StatusPage, "show", lambda page: page.run(["install"]))
    with pytest.raises(click.exceptions.Exit):
        _open_status(tmp_path, StatusReport(Stores(tmp_path)), color=False)
    invoke.assert_called_once_with(["--home", str(tmp_path), "--no-color", "install"], standalone_mode=False)


def test_status_opens_install_for_an_incomplete_hub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / ".legion/configuration/personalisation.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"schemaVersion":1,"knowledgeEnabled":true,"agents":[]}', encoding="utf-8")
    (tmp_path / ".legion/knowledge").mkdir()
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    [issue] = json.loads(result.output)["data"]["issues"]
    assert issue["code"] == "knowledge.unavailable"
    assert issue["fix"]["command"].endswith(" install")
    commands = []
    output = read_status_screen(StatusPage(StatusReport(Stores(tmp_path)), commands.append, color=False), monkeypatch, key="\r")
    assert "The knowledge hub is incomplete or damaged." in output
    assert "Repair" in output
    assert commands == [["install"]]


def test_status_reports_a_failed_channel_read_while_post_is_ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    caps = Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"}))
    with open_test_post(tmp_path, session_exists=lambda _: False) as post:
        set_test_channel(post, Channel(id="lantern", name="Lantern", mode="simple", own_program=True, capabilities=caps))
    monkeypatch.setattr(HostClient, "health", lambda client: running(client).model_copy(update={"channels": None}))
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["legion"]["service"]["state"] == "running"
    assert data["legion"]["post"] == "Ready"
    assert data["channels"] == [{"id": "lantern", "name": "Lantern", "kind": "own-program", "state": "Unknown"}]
    assert [(issue["code"], issue["item"]) for issue in data["issues"]] == [("check.failed", "Channels")]


def test_status_enter_opens_the_faulty_channel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    channels = [
        {"id": "lantern", "name": "Lantern", "kind": "lantern", "state": "Connecting"},
        {"id": "quill", "name": "Quill", "kind": "quill", "state": "Another program is using this channel."},
    ]
    health = Health.model_validate({**running(HostClient(ServiceFolder(tmp_path))).model_dump(), "channels": channels})
    monkeypatch.setattr(HostClient, "health", lambda _: health)
    opened = Mock(return_value="")
    monkeypatch.setattr(ChannelPage, "show", opened)
    report = StatusReport(Stores(tmp_path))
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert data["channels"] == channels[::-1]
    assert [issue["code"] for issue in data["issues"]] == ["channel.connection"]
    assert data["issues"][0]["message"].startswith(channels[1]["state"])
    output = select_issue(StatusPage(report, lambda _: pytest.fail("expected a channel page"), color=False), monkeypatch)
    opened.assert_called_once_with("quill")
    assert "Status / 1 problem" in output
    assert output.index("Quill") < output.index("Lantern")
    assert "Open channel" in output
    assert "Another program is using this channel." in output


@pytest.mark.parametrize("answer", ["y\n", "n\n", "\x03"])
def test_status_page_asks_before_signin_and_rereads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    write_configuration(tmp_path, worker_os="linux", tool="claude")
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "linux")
    monkeypatch.setattr(HostClient, "health", running)
    commands = []

    def signin(args: list[str]) -> None:
        commands.append(args)
        ready = tmp_path / ".legion/agents/claude-a/.credentials.json"
        ready.parent.mkdir(parents=True)
        ready.touch()

    page = StatusPage(StatusReport(Stores(tmp_path)), signin, color=False)
    if answer == "\x03":
        monkeypatch.setattr(click, "confirm", Mock(side_effect=click.Abort))
    output = select_issue(page, monkeypatch, answers=answer)

    assert "Signed out" in output
    assert "Sign in" in output
    assert commands == ([["account", "signin", "claude-a"]] if answer == "y\n" else [])
    if commands:
        assert "Older setup" not in output
        assert StatusReport(Stores(tmp_path)).read().data.issues == []


def test_status_page_opens_the_existing_deploy_action(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_configuration(tmp_path)
    monkeypatch.setattr(HostClient, "health", running)
    ready = tmp_path / ".legion/agents/codex-a/auth.json"
    ready.parent.mkdir(parents=True)
    ready.touch()
    calls = []

    def deploy(args: list[str]) -> None:
        calls.append(args)
        write_configuration(tmp_path, worker_os="linux")

    page = StatusPage(StatusReport(Stores(tmp_path)), deploy, color=False)
    assert "Update" in select_issue(page, monkeypatch)
    assert calls == [["remote", "deploy", "build-box"]]
    assert StatusReport(Stores(tmp_path)).read().data.issues == []


def test_status_keeps_rows_and_pointer_when_read_after_fix_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_configuration(tmp_path, worker_os="linux", tool="claude")
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "linux")
    monkeypatch.setattr(HostClient, "health", running)
    monkeypatch.setattr(click, "confirm", lambda _: True)
    report = StatusReport(Stores(tmp_path))
    reading = report.read()
    finish_read = Event()
    commands: list[list[str]] = []

    def read() -> Reading[StatusData]:
        if commands:
            eventually(finish_read.is_set, "permission to fail the read", timeout=10)
            raise OSError("fixture report failed after sign-in")
        return reading

    monkeypatch.setattr(report, "read", read)
    page = StatusPage(report, commands.append, color=False)
    with terminal(monkeypatch, None, rows=32) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def displays(*parts: str) -> bool:
            rows = shown(screen.getvalue(), 100, 32)
            return all(any(part in row for row in rows) for part in parts)

        def check() -> None:
            def keeps_issue() -> bool:
                return any(row.startswith("❯") and "claude-a" in row and "Signed out" in row for row in shown(screen.getvalue(), 100, 32))

            try:
                eventually(keeps_issue, "sign-in issue selected", timeout=8)
                pipe.send_text("\r")
                eventually(lambda: displays("Loading…"), "read after sign-in", timeout=8)
                kept_while_loading = keeps_issue() and displays("build-box")
                finish_read.set()
                eventually(lambda: displays("Read failed."), "read after sign-in failed", timeout=8)
                assert keeps_issue()
                assert displays("build-box")
                assert kept_while_loading
                assert commands == [["account", "signin", "claude-a"]]
            finally:
                finish_read.set()
                pipe.send_text("\x1b")

        driving = driver.submit(check)
        page.show()
        driving.result()


def test_status_page_retries_an_unknown_check_and_keeps_other_sections(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_configuration(tmp_path, worker_os="linux")
    ready = tmp_path / ".legion/agents/codex-a/auth.json"
    ready.parent.mkdir(parents=True)
    ready.touch()
    failed = False

    def health(client: HostClient) -> Health:
        nonlocal failed
        if not failed:
            failed = True
            raise OSError("fixture read interrupted")
        return running(client)

    monkeypatch.setattr(HostClient, "health", health)
    report = StatusReport(Stores(tmp_path))
    page = StatusPage(report, lambda _: pytest.fail("a retry cannot run a repair command"), color=False)
    output = select_issue(page, monkeypatch, details="Service check failed: fixture read interrupted", refreshed="Running")
    assert "fixture read interrupted" in output
    assert "Check again" in output
    assert "codex-a" in output
    assert "build-box" in output
    assert "Running" in output


def test_healthy_status_enter_leaves_the_page(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_configuration(tmp_path, worker_os="linux")
    ready = tmp_path / ".legion/agents/codex-a/auth.json"
    ready.parent.mkdir(parents=True)
    ready.touch()
    monkeypatch.setattr(HostClient, "health", running)
    report = StatusReport(Stores(tmp_path))
    output = read_status_screen(StatusPage(report, lambda _: pytest.fail("healthy rows cannot run a command"), color=False), monkeypatch, key="\r")
    assert "❯ Back" in output
    assert "❯ ● codex-a" not in output


def test_f5_refreshes_status_and_keeps_the_selected_worker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_configuration(tmp_path, tool="claude")
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "linux")
    monkeypatch.setattr(HostClient, "health", running)
    ready = tmp_path / ".legion/agents/claude-a/.credentials.json"
    ready.parent.mkdir(parents=True)
    ready.touch()
    report = StatusReport(Stores(tmp_path))
    read = report.read
    first = True

    def read_after_opening_failure() -> Reading[StatusData]:
        nonlocal first
        if first:
            first = False
            raise OSError("fixture report failed on open")
        return read()

    monkeypatch.setattr(report, "read", read_after_opening_failure)
    page = StatusPage(report, lambda _: pytest.fail("no repair expected"), color=False)

    with terminal(monkeypatch, None, rows=32) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def displays(*parts: str) -> bool:
            frame = "\n".join(shown(screen.getvalue(), 100, 32))
            return all(part in frame for part in parts)

        def change() -> None:
            try:
                eventually(lambda: displays("Read failed.", "❯ Back"), "failed opening read", timeout=8)
                pipe.send_text("\x1b[15~")
                eventually(lambda: displays("Status / 1 problem", "❯ build-box"), "worker selected", timeout=8)
                assert displays("[F5] Refresh")
                ready.unlink()
                pipe.send_text("\x1b[15~")
                eventually(lambda: displays("Status / 2 problems", "Signed out", "❯ build-box"), "new issue with worker still selected", timeout=8)
                write_configuration(tmp_path, worker_os="linux", tool="claude")
                pipe.send_text("\x1b[15~")
                eventually(lambda: displays("Status / 1 problem", "❯ Back"), "Back selected when the worker is repaired", timeout=8)
                pipe.send_text("\r")
            except BaseException:
                pipe.send_text("\x1b")
                raise

        driving = driver.submit(change)
        page.show()
        driving.result()


def test_status_refresh_keeps_its_last_reading_until_recovery_and_can_close_while_reading(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    report = StatusReport(Stores(tmp_path))
    reading = report.read()
    reads = 0
    finish_unchanged = Event()
    finish_retry = Event()
    slow_read = Event()
    finish_read = Event()
    read_finished = Event()
    page_closed = Event()

    def read() -> Reading[StatusData]:
        nonlocal reads
        reads += 1
        if reads == 2:
            eventually(finish_unchanged.is_set, "permission to finish the unchanged read", timeout=10)
        if reads == 3:
            raise OSError("fixture report failed")
        if reads == 4:
            eventually(finish_retry.is_set, "permission to finish the retry", timeout=10)
        if reads == 5:
            slow_read.set()
            eventually(finish_read.is_set, "permission to finish the read", timeout=10)
            read_finished.set()
        return reading

    monkeypatch.setattr(report, "read", read)
    page = StatusPage(report, lambda _: pytest.fail("no repair expected"), color=False)
    with terminal(monkeypatch, None, rows=32) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def check() -> None:
            def frame() -> str:
                return "\n".join(shown(screen.getvalue(), 100, 32))

            warning = "Read failed."
            try:
                eventually(lambda: "No workers yet." in frame(), "initial report", timeout=8)
                lines = frame().splitlines()
                refresh_row = next(index for index, line in enumerate(lines) if line.strip() == "Refresh")
                assert lines[refresh_row - 1].startswith("──")
                assert lines[refresh_row + 1].strip() == ""
                assert lines[refresh_row + 2].strip() == "❯ Back"
                deadline = monotonic() + 2.2

                def stayed_idle() -> bool:
                    assert reads == 1
                    return monotonic() >= deadline

                eventually(stayed_idle, "no read without a trigger", timeout=8)
                pipe.send_text("\x1b[15~")
                eventually(lambda: "Loading…" in frame(), "unchanged refresh started", timeout=8)
                finish_unchanged.set()
                eventually(lambda: reads == 2 and "Loading…" not in frame() and "❯ Back" in frame(), "unchanged report leaves Back selected", timeout=8)
                pipe.send_text("\x1b[15~")
                eventually(lambda: warning in frame(), "failed report warning", timeout=8)
                assert "No workers yet." in frame()
                assert "fixture report failed" not in frame()
                pipe.send_text("\x1b[15~")
                eventually(lambda: "Read failed. Loading…" in frame(), "retry and warning appear on the same line", timeout=8)
                finish_retry.set()
                eventually(lambda: warning not in frame() and "❯ Back" in frame(), "F5 retry clears the warning", timeout=8)
                pipe.send_text("\x1b[A\r")
                eventually(slow_read.is_set, "slow read started", timeout=8)
                eventually(lambda: "Loading…" in frame(), "reading indicator", timeout=8)
                pipe.send_text("\x1b[15~\x1b[B")
                eventually(lambda: "❯ Back" in frame(), "keys work while reading", timeout=8)
                assert reads == 5
                pipe.send_text("\x1b")
                eventually(page_closed.is_set, "Escape closes Status before the slow read finishes", timeout=3)
            finally:
                pipe.send_text("\x1b")
                finish_unchanged.set()
                finish_retry.set()
                finish_read.set()

            eventually(read_finished.is_set, "the in-flight read finishes", timeout=8)
            assert reads == 5

        driving = driver.submit(check)
        try:
            page.show()
        finally:
            page_closed.set()
        driving.result()


def read_status_screen(page: StatusPage, monkeypatch: pytest.MonkeyPatch, *, columns: int = 100, rows: int = 32, color: bool = False, key: str = "\x1b") -> str:
    with terminal(monkeypatch, None, columns=columns, rows=rows, color=color) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def close() -> None:
            try:
                eventually(lambda: any(line.startswith("Legion ─") for line in shown(screen.getvalue(), columns, rows)), "Status report loaded", timeout=8)
            finally:
                pipe.send_text(key)

        driving = driver.submit(close)
        page.show()
        driving.result()
        return screen.getvalue()


def select_issue(page: StatusPage, monkeypatch: pytest.MonkeyPatch, *, answers: str = "", details: str = "", refreshed: str = "", columns: int = 100) -> str:
    with terminal(monkeypatch, None, answers, columns=columns, rows=32) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)
        closed = Event()

        def report_visible(output: str) -> bool:
            return any(line.startswith("Legion ─") for line in shown(output, columns, 32))

        def press_keys() -> None:
            try:
                eventually(lambda: report_visible(screen.getvalue()), "Status rendered", timeout=8)
                before_action = len(screen.getvalue())
                pipe.send_text("\r")
                if details:
                    try:
                        eventually(lambda: details in screen.getvalue()[before_action:], "Details rendered", timeout=5)
                    finally:
                        before_action = len(screen.getvalue())
                        pipe.send_text("\r")
                eventually(lambda: report_visible(screen.getvalue()[before_action:]), "Status refreshed", timeout=8)
                if refreshed:
                    eventually(lambda: refreshed in screen.getvalue()[before_action:], refreshed, timeout=8)
            finally:
                # A page that is just opening can miss a key.
                while not closed.is_set():
                    pipe.send_text("\x1b")
                    closed.wait(0.2)

        driving = driver.submit(press_keys)
        try:
            page.show()
        finally:
            closed.set()
        driving.result()
        return screen.getvalue()


def test_unreadable_service_receipt_does_not_change_status_files(tmp_path: Path) -> None:
    write_configuration(tmp_path, worker_os="linux")
    stamp = tmp_path / ".legion/version"
    stamp.write_text("0.0.1\n", encoding="utf-8")
    receipt = tmp_path / ".legion/service/state.json"
    receipt.parent.mkdir()
    receipt.write_text("{}", encoding="utf-8")
    lock = receipt.with_name("service.lock")
    lock.write_text("fixture", encoding="utf-8")
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in (stamp, receipt, lock)}

    with FileLock(lock, preserve_lock_file=True):
        result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    [issue] = [issue for issue in data["issues"] if issue["item"] == "Service"]
    assert issue == {"code": "check.failed", "item": "Service", "message": "Legion service is running but does not answer", "fix": None}
    assert data["accounts"][0]["id"] == "codex-a"
    assert data["workers"][0]["id"] == "build-box"
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before} == before


@pytest.fixture
def login_available(monkeypatch: pytest.MonkeyPatch) -> Mock:
    service = Mock(spec=Service)
    service.status.return_value = ServiceStatus.NOT_REGISTERED
    build_container = _container.build_container

    def with_fake_login(home: Path) -> DI:
        container = build_container(home)
        container.register(Service, priority=Priority.HIGH).factory(lambda: service)
        return container

    monkeypatch.setattr(_container, "build_container", with_fake_login)
    return service


@pytest.mark.usefixtures("login_available")
def test_stale_receipt_offers_start_without_contacting_its_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "other home"
    folder = ServiceFolder(home)
    assert folder.prepare()
    folder.publish(ServiceState(port=9090, health=running(HostClient(folder)), key=SecretStr("1" * 64)))
    folder.lock.touch()
    monkeypatch.setattr(httpx, "Client", Mock(side_effect=AssertionError("stale port contacted")))
    result = CliRunner().invoke(main, ["--home", str(home), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    [issue] = data["issues"]
    assert data["legion"]["service"]["state"] == "stopped"
    assert issue["code"] == "service.stopped"
    assert issue["fix"]["command"] == f"legion --home '{home}' service register"
    assert folder.state.exists()


def test_status_while_service_starts_never_offers_start(tmp_path: Path, login_available: Mock) -> None:
    folder = ServiceFolder(tmp_path)
    assert folder.prepare()
    with folder.acquire():
        report = StatusReport(Stores(tmp_path)).read().data
    [issue] = report.issues
    assert issue.fix is None
    assert "starting. Try again." in issue.message
    login_available.status.assert_not_called()


@pytest.mark.parametrize("answer", ["y\n", "n\n", "\x03"])
def test_status_start_names_the_version_and_respects_the_answer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], login_available: Mock, answer: str) -> None:
    calls = []
    page = StatusPage(StatusReport(Stores(tmp_path)), calls.append, color=False)
    question = f"Register Legion {version('legion')} to start now and at login?"
    cancel = Mock(side_effect=click.Abort)
    if answer == "\x03":
        monkeypatch.setattr(click, "confirm", cancel)
    output = select_issue(page, monkeypatch, answers=answer)
    assert "Not running" in output
    assert "Start" in output
    if answer == "\x03":
        cancel.assert_called_once_with(question)
    else:
        assert question in capsys.readouterr().out
    assert calls == ([["service", "register"]] if answer == "y\n" else [])
    login_available.register.assert_not_called()


@pytest.mark.parametrize(
    ("result", "error", "message"),
    [(2, None, "Command exited with status 2."), (None, click.ClickException("fixture failure"), "Error: fixture failure"), (None, click.Abort(), "Cancelled.")],
)
def test_status_command_reports_failure_or_cancel_and_pauses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], result: int | None, error: Exception | None, message: str
) -> None:
    invoke = Mock(return_value=result, side_effect=error)
    pause = Mock()
    monkeypatch.setattr(main, "main", invoke)
    monkeypatch.setattr(click, "pause", pause)
    run_page_command(tmp_path, ["service", "register"], "Status")
    invoke.assert_called_once_with(["--home", str(tmp_path), "service", "register"], standalone_mode=False)
    assert message in capsys.readouterr().err
    pause.assert_called_once_with("Press any key to return to Status.")


@pytest.mark.parametrize("post_error", [None, "This version of Legion cannot open the letter store."])
def test_status_reports_post_unavailable_and_the_running_service_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, post_error: str | None) -> None:
    monkeypatch.setattr(HostClient, "health", lambda host: running(host).model_copy(update={"post_available": False, "post_error": post_error}))
    report = StatusReport(Stores(tmp_path)).read().data
    [issue] = report.issues
    assert issue.code == "post.unavailable"
    assert issue.message == (post_error or "The service reports that Post is unavailable")
    assert report.legion.service.version == version("legion")
    assert report.legion.post == "Unavailable"


def test_status_reports_a_saved_port_that_cannot_be_bound(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"schemaVersion":1,"agents":[],"service_port":49152}', encoding="utf-8")
    monkeypatch.setattr(socket, "create_connection", Mock(return_value=nullcontext()))
    error = "Port 49152 is taken or blocked, so Legion is not running. Choose another port in Options."
    report = StatusReport(Stores(tmp_path)).read().data
    [issue] = report.issues
    assert issue.code == "service.port_unavailable"
    assert issue.message == error
    assert report.legion.service.state == "stopped"
    output = CliRunner().invoke(main, ["--home", str(tmp_path), "status"])
    assert error in output.output
    monkeypatch.setattr(HostClient, "health", running)
    assert StatusReport(Stores(tmp_path)).read().data.issues == []


@pytest.mark.parametrize("columns", [100, 80, 40])
def test_status_page_keeps_states_and_actions_at_narrow_widths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, columns: int) -> None:
    page = status_with_three_problems(tmp_path, monkeypatch, color=False)
    output = read_status_screen(page, monkeypatch, columns=columns, rows=36)
    for word in ("3 problems", "Running", "Signed out", "Sign in", "Ready", "Older version", "Update", "Repair"):
        assert word in output
    assert "fixture failure" not in output
    if columns >= 80:
        assert "since yesterday" in output


def test_status_page_uses_the_semantic_colours(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    page = status_with_three_problems(tmp_path, monkeypatch, color=True)
    output = read_status_screen(page, monkeypatch, color=True)
    for word, colour in [("Running", "88;201;139"), ("Ready", "88;201;139"), ("Signed out", "168;152;120"), ("Older version", "168;152;120"), ("Legion could not finish updating.", "240;100;116")]:
        assert any(f"38;2;{colour}" in line and word in line for line in output.splitlines())


def test_status_page_repairs_the_unfinished_update(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    page = status_with_three_problems(tmp_path, monkeypatch, color=False)
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    [issue] = [issue for issue in json.loads(result.output)["data"]["issues"] if issue["code"] == "version.handover_failed"]
    assert issue["fix"]["command"].endswith(" install")
    commands: list[list[str]] = []
    page.run = commands.append
    output = read_status_screen(page, monkeypatch, columns=160, key="\r")
    assert "Repair" in output
    assert "Legion could not finish updating." in output
    assert commands == [["install"]]


@pytest.mark.parametrize("handover", ["install", "uninstall", None])
def test_status_shows_one_row_for_all_waiting_repairs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, handover: str | None) -> None:
    damaged = handover == "install"
    path = tmp_path / ".legion/configuration/personalisation.json"
    path.parent.mkdir(parents=True)
    path.write_text("{" if damaged else '{"schemaVersion":1,"agents":[]}', encoding="utf-8")
    if handover:
        log = tmp_path / _uv_tool.HANDOVER_LOG
        log.parent.mkdir(parents=True)
        operation = "handover" if handover == "install" else "removal"
        log.write_text(f"legion {operation} failed: fixture failure\n", encoding="utf-8")
    commands: list[list[str]] = []
    page = StatusPage(StatusReport(Stores(tmp_path)), commands.append, color=False)
    output = read_status_screen(page, monkeypatch, columns=130)
    assert ("2 things need your yes" in output) is damaged
    if handover == "uninstall":
        assert "Legion could not finish uninstalling" in output
        assert "Repair" not in output
    if damaged:
        read_status_screen(page, monkeypatch, columns=130, key="\r")
    assert commands == ([["install"]] if damaged else [])


def status_with_three_problems(home: Path, monkeypatch: pytest.MonkeyPatch, *, color: bool) -> StatusPage:
    write_configuration(home, worker_os="linux", worker_version="0.1.0", tool="claude")
    settings = home / ".legion/configuration/personalisation.json"
    data = json.loads(settings.read_bytes())
    data["agents"].append({"id": "codex-b", "tool": "codex", "configDir": "~/.legion/agents/codex-b"})
    settings.write_text(json.dumps(data), encoding="utf-8")
    ready = home / ".legion/agents/codex-b/auth.json"
    ready.parent.mkdir(parents=True)
    ready.touch()
    log = home / ".legion/temp/uv-tool.log"
    log.parent.mkdir(parents=True)
    log.write_text("legion handover failed: fixture failure\n", encoding="utf-8")
    monkeypatch.setattr(_tool_install, "current_platform", lambda: "linux")
    monkeypatch.setattr(HostClient, "health", running)
    return StatusPage(StatusReport(Stores(home)), lambda _: pytest.fail("no repair expected"), color=color)
