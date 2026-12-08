import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cli_runner import run

from legion.core import _plugin
from legion.core._home import settings_path
from legion.services import status as status_service
from legion.services.status import StatusReport, status

pytest_plugins = ["status_parity"]


@pytest.mark.integration
def test_cli_status_json_is_model_dump(parity_home: tuple[Path, Path], capsys: pytest.CaptureFixture[str]) -> None:
    repo, home = parity_home
    expected = status(repo, home).model_dump(mode="json")
    assert run(["--home", str(home), "status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == expected


@pytest.fixture
def plugin_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", tmp_path)
    manifest = tmp_path / "plugin.json"
    manifest.write_text(json.dumps({"name": "legion", "version": "9.8.7"}), encoding="utf-8")
    return manifest


def test_version_reads_plugin_manifest(plugin_manifest: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--version"]) == 0
    assert capsys.readouterr().out == "legion 9.8.7\n"
    plugin_manifest.write_text(json.dumps({"name": "legion", "version": "9.8.8"}), encoding="utf-8")
    assert run(["--version"]) == 0
    assert capsys.readouterr().out == "legion 9.8.8\n"


def test_unknown_command_exit_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["unknown"]) == 2
    assert "unknown" in capsys.readouterr().err


@pytest.mark.parametrize(
    "words",
    [
        ["container", "info"],
        ["container", "info", "default"],
        ["container", "info", "analysis"],
        ["container", "lock", "analysis", "--build-secret", "PACKAGE_TOKEN", "--runtime-secret", "SERVICE_TOKEN"],
    ],
)
def test_container_command_contract(words: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert run(words) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == f"Container {words[1]} is not available yet.\n"


@pytest.mark.parametrize(
    "words",
    [
        ["add", "codex"],
        ["remove", "--id", "codex-a"],
        ["worker", "setup", "remote-a"],
        ["worker", "remove", "remote-a"],
        ["worker", "signin", "container", "--account", "codex-a"],
        ["account", "add", "--id", "codex-a", "--tool", "codex", "--command", "custom"],
        ["account", "add", "codex", "--worker", "container"],
        ["account", "remove", "--id", "codex-a"],
        ["account", "rename", "--id", "codex-a", "--new-id", "codex-b"],
        ["remote", "update", "remote-a"],
        ["container", "lock"],
    ],
)
def test_removed_or_incomplete_command_is_rejected(words: list[str], tmp_path: Path) -> None:
    assert run(["--home", str(tmp_path), *words]) == 2
    assert list(tmp_path.iterdir()) == []


def test_add_refuses_both_placements_before_creating_settings(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(tmp_path), "account", "add", "codex", "--container", "default", "--remote", "remote-a", "--yes"]) != 0
    assert "Choose either --remote or --container." in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("words", "message"),
    [
        (["codex", "--container", "BadName"], "Use a lowercase container name starting with a letter."),
        (["copilot", "--container", "BadName"], "Use a lowercase container name starting with a letter."),
        (["codex", "--container", ""], "Use a lowercase container name starting with a letter."),
        (["codex", "--remote", "ssh:build-box"], "Use a lowercase SSH alias starting with a letter."),
        (["codex", "--remote", "Bad_Name"], "Use a lowercase SSH alias starting with a letter."),
        (["copilot", "--container", "default"], "Copilot runs on this machine only for now."),
    ],
)
def test_add_rejects_invalid_placement_before_reading_settings(words: list[str], message: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text("intentionally unreadable settings", encoding="utf-8")
    before = set(tmp_path.rglob("*"))

    assert run(["--home", str(tmp_path), "account", "add", *words, "--yes"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err == message + "\n"
    assert set(tmp_path.rglob("*")) == before


def test_container_option_requires_a_value(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["--home", str(tmp_path), "account", "add", "codex", "--container"]) == 2
    assert "requires an argument" in capsys.readouterr().err
    assert list(tmp_path.iterdir()) == []


def test_lock_refuses_the_reserved_default_container(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["container", "lock", "default"]) == 1
    assert capsys.readouterr().err == "default is Legion's own container; choose another name.\n"


def test_inbox_send_read_roundtrip_via_click(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "alternate home"
    repo = tmp_path / "repo"
    repo.mkdir()
    assert run(["--home", str(home), "inbox", "send", "--to", str(repo), "--from", "repo-a", "--text", "hello"]) == 0
    name = capsys.readouterr().out.strip()
    assert list((home / ".legion" / "inbox").glob(f"*/new/{name}"))
    assert run(["--home", str(home), "inbox", "read", "--repo", str(repo)]) == 0
    output = capsys.readouterr().out
    assert "from: repo-a" in output
    assert "    hello" in output


@pytest.mark.integration
def test_relative_home_is_absolute_before_a_verb_receives_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    received: list[Path | None] = []
    report = status(tmp_path, tmp_path / "owner")

    def status_report(_repo: Path, home: Path | None) -> StatusReport:
        received.append(home)
        return report

    monkeypatch.setattr(status_service, "status", status_report)
    assert run(["--home", "owner", "status"]) == 0
    assert received == [tmp_path / "owner"]


@pytest.mark.integration
@pytest.mark.parametrize("source", ["--home", "LEGION_HOME"])
def test_cli_rejects_the_legion_data_folder(tmp_path: Path, source: str) -> None:
    home = tmp_path / "owner home"
    data = home / ".legion"
    (data / "configuration").mkdir(parents=True)
    env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home), "LEGION_HOME": ""}
    args = [sys.executable, "-m", "legion.cli"]
    if source == "--home":
        args.extend(["--home", str(data)])
    else:
        env[source] = str(data)

    result = subprocess.run([*args, "run", "--account", "member-a", "--"], env=env, capture_output=True, text=True, encoding="utf-8", check=False)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == f'Error: {source} points to the .legion folder "{data}". Use its parent "{home}" instead.\n'


@pytest.mark.integration
def test_cli_reports_the_home_when_run_settings_are_missing(tmp_path: Path) -> None:
    home = tmp_path / ".legion"
    home.mkdir()
    result = subprocess.run([sys.executable, "-m", "legion.cli", "--home", str(home), "run", "--account", "member-a", "--"], capture_output=True, text=True, encoding="utf-8", check=False)

    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr == f'No legion settings yet at "{home / ".legion/configuration/personalisation.json"}". Run legion account add <tool> to add an account.\n'


@pytest.mark.integration
def test_validate_accepts_an_omitted_worker_and_reports_an_unknown_one(tmp_path: Path) -> None:
    home = tmp_path / "owner"
    file = settings_path(home)
    file.parent.mkdir(parents=True)
    account = {"id": "member-a", "tool": "codex", "configDir": str(home / "profile")}
    data = {"schemaVersion": 1, "agents": [account], "channels": []}
    args = [sys.executable, "-m", "legion.cli", "--home", str(home), "validate"]

    file.write_text(json.dumps(data), encoding="utf-8")
    valid = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, check=False)
    assert valid.returncode == 0, valid.stdout + valid.stderr

    account.pop("configDir")
    account["worker"] = "ssh:missing"
    file.write_text(json.dumps(data), encoding="utf-8")
    invalid = subprocess.run(args, cwd=tmp_path, capture_output=True, text=True, check=False)
    assert invalid.returncode == 1
    assert invalid.stdout.splitlines() == ["agents: account 'member-a' names unknown worker 'missing'"]
    assert invalid.stderr == ""


@pytest.mark.integration
def test_help_does_not_import_command_modules() -> None:
    script = (
        "import sys\n"
        "from legion import cli as _cli\n"
        "try:\n"
        "    _cli.main(['--help'])\n"
        "except SystemExit:\n"
        "    pass\n"
        "loaded = [name for name in ('legion.services.channels._bridge', 'legion.services.channels._telegram', 'legion.services.channels._inbox', "
        "'legion.core._validate', 'legion.core._settings_models', 'pydantic', 'asyncio') if name in sys.modules]\n"
        "assert not loaded, loaded\n"
    )
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_help_verb_lists_every_verb_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["help"]) == 0
    output = capsys.readouterr().out
    assert "--home" in output
    for verb in ("inbox", "telegram", "validate", "setup", "account", "remote", "container", "status", "limits", "update", "uninstall", "pick", "wait", "help"):
        assert f"  {verb} " in output


def test_help_offers_wait_but_no_dispatch_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["help"]) == 0
    output = capsys.readouterr().out
    assert "Wait for a dispatched member and print its result" in output
    assert "  dispatch " not in output
    assert "_dispatch-run" not in output
    assert run(["dispatch", "--help"]) == 2
    assert "No such command 'dispatch'" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("words", "message"),
    [
        (["--force"], "--force requires --check"),
        (["--check", "--yes"], "--yes cannot be used with --check"),
        (["-Yes"], "No such option '-Y'."),
        (["extra"], "Got unexpected extra argument (extra)"),
        (["--check", "extra"], "Got unexpected extra argument (extra)"),
        (["--check", "--unknown"], "No such option '--unknown'."),
        (["--unknown"], "No such option '--unknown'."),
    ],
)
def test_update_usage_errors_are_plain(words: list[str], message: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["update", *words]) == 2
    assert f"Error: {message}\n" in capsys.readouterr().err


def test_update_help_lists_its_options(capsys: pytest.CaptureFixture[str]) -> None:
    assert run(["update", "--help"]) == 0
    output = capsys.readouterr().out
    assert "Usage: legion update [OPTIONS]" in output
    for option in ("--check", "--force", "--yes", "--help"):
        assert option in output


@pytest.mark.parametrize("seconds", ["nan", "inf", "-1"])
def test_wait_rejects_a_timeout_that_is_not_a_finite_count(tmp_path: Path, seconds: str) -> None:
    assert run(["--home", str(tmp_path), "wait", "task-1", "--timeout", seconds]) == 2
