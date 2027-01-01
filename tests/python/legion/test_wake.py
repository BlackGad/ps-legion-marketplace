import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock

import pytest
from conftest import REPO
from launcher_fakes import (
    WINDOWS,
    agent,
    fake_cli,
    only_on_path,
)
from legion.core._launch_record import GuardianLaunch
from legion.core._run import RunResult
from legion.core._settings_models import Agent
from legion.services.foundry._az import AzAccessToken
from legion.services.sessions import _wake
from settings_fakes import save_settings, settings_for
from ssh_fake import windows_executable


def launch(home: Path) -> GuardianLaunch:
    return GuardianLaunch("codex", "codex-a", "a" * 32, "keeper", home, session_id="2000", thread="fixture-thread")


def test_wake_uses_the_registered_command_and_clean_account_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = fake_cli(tmp_path / "bin", "codex")
    profile = tmp_path / "profile"
    save_settings(tmp_path, settings_for(agent("codex-a", profile, command=str(program))))
    monkeypatch.setenv("PATH", str(tmp_path))
    for name in ("__PYVENV_LAUNCHER__", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"):
        monkeypatch.setenv(name, "fixture")
    command = Mock(return_value=RunResult(exit_code=0, output="", error="", timed_out=False))
    monkeypatch.setattr(_wake, "run_command", command)
    warnings: list[str] = []

    pointer = "Read a & b | (now) <later>."
    assert _wake.wake(launch(tmp_path), pointer, tmp_path, warnings.append)
    assert command.call_args.args == (str(program), ["queue", "--thread", "fixture-thread", "--message", pointer])
    env = command.call_args.kwargs["env"]
    assert env["CODEX_HOME"] == str(profile)
    assert env["LEGION_HOME"] == str(tmp_path)
    assert not {"__PYVENV_LAUNCHER__", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"} & env.keys()
    assert not warnings

    command.reset_mock()
    if WINDOWS:
        assert not _wake.wake(launch(tmp_path), "Read %variable%!", tmp_path, warnings.append)
        command.assert_not_called()
    warnings.clear()
    assert not _wake.wake(replace(launch(tmp_path), account="missing"), pointer, tmp_path, warnings.append)
    assert warnings == ["message saved; Codex wake failed."]
    command.assert_not_called()


def test_foundry_wake_allows_fifteen_seconds_per_step_and_never_logs_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = fake_cli(tmp_path / "bin", "codex")
    only_on_path(monkeypatch, program.parent)
    data = agent("codex-a", tmp_path / "profile").model_dump(by_alias=True, exclude_none=True)
    data["provider"] = {"kind": "foundry", "endpoint": "https://fixture.cognitiveservices.azure.com", "default": "gpt-test", "deployments": [{"name": "gpt-test"}]}
    save_settings(tmp_path, settings_for(Agent.model_validate(data)))
    token = Mock(return_value=AzAccessToken.model_validate({"accessToken": "fixture"}))
    monkeypatch.setattr(_wake, "check_token", token)
    command = Mock(return_value=RunResult(exit_code=1, output="", error="fixture private output", timed_out=True))
    monkeypatch.setattr(_wake, "run_command", command)
    warnings: list[str] = []

    assert not _wake.wake(launch(tmp_path), "Read Post.", tmp_path, warnings.append)
    token.assert_called_once_with(login=False, timeout=15)
    assert command.call_args.kwargs["timeout"] == 15
    assert warnings == ["message saved; Codex wake failed."]


@pytest.mark.integration
@pytest.mark.skipif(not WINDOWS, reason="Windows executable search")
def test_wake_shim_looks_for_node_from_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project = tmp_path / "project"
    project.mkdir()
    home = tmp_path / "legion-home"
    home.mkdir()
    bin_folder = tmp_path / "bin"
    bin_folder.mkdir()
    shim = bin_folder / "codex.cmd"
    shim.write_text("@echo off\nnode\n", encoding="utf-8")
    (bin_folder / "node.cmd").write_text("@exit /b 0\n", encoding="utf-8")
    script = tmp_path / "unexpected_node.py"
    script.write_text("raise SystemExit(7)\n", encoding="utf-8")
    save_settings(home, settings_for(agent("codex-a", home / "profile", command=str(shim))))
    only_on_path(monkeypatch, bin_folder)
    monkeypatch.chdir(project)
    warnings: list[str] = []

    assert _wake.wake(launch(home), "Read Post.", home, warnings.append), warnings
    windows_executable(project / "node.exe", [sys.executable, str(script)])
    assert _wake.wake(launch(home), "Read Post.", home, warnings.append), warnings


@pytest.mark.integration
def test_codex_wake_role_returns_queue_arguments(tmp_path: Path) -> None:
    script = REPO / "plugins/legion/skills/legion-codex/overseer.py"
    result = subprocess.run(
        [sys.executable, "-I", "-X", "utf8", str(script)],
        input='{"call":"wake","profile":"unused","launch":"fixture","thread":"chat","message":"Read Inbox."}',
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"args": ["queue", "--thread", "chat", "--message", "Read Inbox."]}


@pytest.mark.integration
def test_claude_wake_hook_follows_clear_and_consumes_a_signal_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = REPO / "plugins/legion/hooks/claude-wake.py"
    profile = tmp_path / "profile"
    profile.mkdir()
    launch_id = "a" * 32
    for name in ("LEGION_ROLE", "LEGION_TASK"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(profile))
    monkeypatch.delenv("LEGION_LAUNCH_ID", raising=False)

    def hook(event: str, thread: str, path: str = "") -> subprocess.CompletedProcess[str]:
        data = {"hook_event_name": event, "session_id": thread, "file_path": path}
        return subprocess.run([sys.executable, "-I", "-S", str(script)], input=json.dumps(data), capture_output=True, text=True, timeout=120, check=False)

    current = replace(launch(tmp_path), tool="claude", account="claude-a")
    save_settings(tmp_path, settings_for(agent("claude-a", profile, "claude")))
    warnings: list[str] = []
    assert not _wake.wake(current, "Read Inbox.", tmp_path, warnings.append)
    assert hook("SessionStart", current.thread).stdout == ""
    monkeypatch.setenv("LEGION_LAUNCH_ID", launch_id)
    for key in ("LEGION_TASK", "LEGION_ROLE"):
        with monkeypatch.context() as patch:
            patch.setenv(key, "member")
            assert hook("SessionStart", current.thread).stdout == ""
    [watched] = json.loads(hook("SessionStart", current.thread).stdout)["hookSpecificOutput"]["watchPaths"]
    assert Path(watched).is_file()
    assert _wake.wake(replace(current, thread="other"), "Wrong chat.", tmp_path, warnings.append)
    assert hook("FileChanged", current.thread, watched).returncode == 0
    assert _wake.wake(current, "Read Inbox.", tmp_path, warnings.append)
    assert hook("FileChanged", current.thread, str(profile / "other")).returncode == 0

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: hook("FileChanged", current.thread, watched), range(2)))
    assert sorted((result.returncode, result.stderr) for result in results) == [(0, ""), (2, "Read Inbox.\n")]

    assert hook("SessionEnd", current.thread).returncode == 0
    assert not Path(watched).exists()
    assert not _wake.wake(current, "Read Inbox.", tmp_path, warnings.append)
    cleared = replace(current, thread="after-clear")
    assert json.loads(hook("SessionStart", cleared.thread).stdout)["hookSpecificOutput"]["watchPaths"] == [watched]
    assert _wake.wake(cleared, "Read Inbox.", tmp_path, warnings.append)
    delivery = hook("FileChanged", cleared.thread, watched)
    assert (delivery.returncode, delivery.stderr) == (2, "Read Inbox.\n")
    assert hook("SessionEnd", cleared.thread).returncode == 0
    assert not list(profile.iterdir())
