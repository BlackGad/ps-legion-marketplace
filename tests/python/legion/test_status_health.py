import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import pytest
from cli_runner import terminal
from click.testing import CliRunner
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from waiting import eventually

from legion.cli import main
from legion.cli._status_page import StatusPage
from legion.cli.reports._status import StatusReport
from legion.host._health import Health
from legion.host._host_client import HostClient
from legion.services.stores import Stores


def test_status_json_reports_only_legion_health(tmp_path: Path) -> None:
    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    assert set(data) == {"legion", "accounts", "workers", "issues"}
    assert data["accounts"] == data["workers"] == []
    assert not tmp_path.joinpath(".legion").exists()


def write_configuration(home: Path, *, worker_os: str | None = None) -> None:
    worker = {"id": "build-box", "identity": "a" * 32}
    if worker_os is not None:
        worker["os"] = worker_os
    settings = home / ".legion/configuration/personalisation.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "channels": [],
                "knowledgeEnabled": False,
                "agents": [
                    {"id": "codex-a", "tool": "codex", "configDir": "~/.legion/agents/codex-a"},
                    {"id": "claude-remote", "tool": "claude", "worker": "ssh:build-box"},
                ],
                "workers": [worker],
            }
        ),
        encoding="utf-8",
    )


def running(_host: HostClient) -> Health:
    return Health(pid=1, started_at=datetime(2026, 12, 23, 8, 12, tzinfo=UTC), version="0.55.0", post_available=True)


@pytest.mark.parametrize("approved", [True, False])
def test_status_page_asks_before_signin_and_rereads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, approved: bool) -> None:
    write_configuration(tmp_path, worker_os="linux")
    monkeypatch.setattr(HostClient, "health", running)
    commands = []

    def signin(args: list[str]) -> None:
        commands.append(args)
        ready = tmp_path / ".legion/agents/codex-a/auth.json"
        ready.parent.mkdir(parents=True)
        ready.touch()

    page = StatusPage(StatusReport(Stores(tmp_path)), signin, color=False)
    output = select_issue(page, monkeypatch, answers="y\n" if approved else "n\n")

    assert "Signed out" in output
    assert "Sign in" in output
    assert commands == ([["account", "signin", "codex-a"]] if approved else [])
    if approved:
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
    output = select_issue(page, monkeypatch)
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
    with terminal(monkeypatch, "\r", rows=32) as screen:
        StatusPage(report, lambda _: pytest.fail("healthy rows cannot run a command"), color=False).show()
    assert "Back" in screen.getvalue()
    assert "❯ ● codex-a" not in screen.getvalue()


def select_issue(page: StatusPage, monkeypatch: pytest.MonkeyPatch, *, answers: str = "") -> str:
    with terminal(monkeypatch, None, answers, rows=32) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def press_keys() -> None:
            try:
                eventually(lambda: "Legion ─" in screen.getvalue(), "Status rendered")
                pipe.send_text("\r")
                eventually(lambda: screen.getvalue().count("Legion ─") >= 2, "Status refreshed")
            finally:
                pipe.send_text("\x1b")

        driving = driver.submit(press_keys)
        page.show()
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

    result = CliRunner().invoke(main, ["--home", str(tmp_path), "status", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)["data"]
    [issue] = [issue for issue in data["issues"] if issue["item"] == "Service"]
    assert issue == {"code": "check.failed", "item": "Service", "message": "Legion service state is unavailable", "fix": None}
    assert data["accounts"][0]["id"] == "codex-a"
    assert data["workers"][0]["id"] == "build-box"
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in before} == before
