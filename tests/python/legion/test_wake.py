from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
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


def launch(home: Path) -> GuardianLaunch:
    return GuardianLaunch("codex", "codex-a", "a" * 32, "keeper", home, "", session_id="2000", thread="fixture-thread")


def test_nudge_uses_the_registered_command_and_clean_account_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = fake_cli(tmp_path / "bin", "codex")
    profile = tmp_path / "profile"
    save_settings(tmp_path, settings_for(agent("codex-a", profile, command=str(program))))
    monkeypatch.setenv("PATH", str(tmp_path))
    for name in ("TELEGRAM_BOT_TOKEN", "__PYVENV_LAUNCHER__", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"):
        monkeypatch.setenv(name, "fixture")
    command = Mock(return_value=RunResult(exit_code=0, output="", error="", timed_out=False))
    monkeypatch.setattr(_wake, "run_command", command)
    warnings: list[str] = []

    pointer = "Read a & b | (now) <later>."
    assert _wake.nudge(launch(tmp_path), pointer, tmp_path, warnings.append)
    assert command.call_args.args == (str(program), ["queue", "--thread", "fixture-thread", "--message", pointer])
    env = command.call_args.kwargs["env"]
    assert env["CODEX_HOME"] == str(profile)
    assert env["LEGION_HOME"] == str(tmp_path)
    assert not {"TELEGRAM_BOT_TOKEN", "__PYVENV_LAUNCHER__", "UV_PROJECT_ENVIRONMENT", "VIRTUAL_ENV"} & env.keys()
    assert not warnings

    command.reset_mock()
    if WINDOWS:
        assert not _wake.nudge(launch(tmp_path), "Read %variable%!", tmp_path, warnings.append)
        command.assert_not_called()
    warnings.clear()
    assert not _wake.nudge(replace(launch(tmp_path), account="missing"), pointer, tmp_path, warnings.append)
    assert warnings == ["message saved; Codex nudge failed."]
    command.assert_not_called()


def test_foundry_wake_shares_one_deadline_and_never_logs_in(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    program = fake_cli(tmp_path / "bin", "codex")
    only_on_path(monkeypatch, program.parent)
    data = agent("codex-a", tmp_path / "profile").model_dump(by_alias=True, exclude_none=True)
    data["provider"] = {"kind": "foundry", "endpoint": "https://fixture.cognitiveservices.azure.com", "default": "gpt-test", "deployments": [{"name": "gpt-test"}]}
    save_settings(tmp_path, settings_for(Agent.model_validate(data)))
    clock = iter([100.0, 100.5, 104.0])
    monkeypatch.setattr(_wake, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    token = Mock(return_value=AzAccessToken.model_validate({"accessToken": "fixture"}))
    monkeypatch.setattr(_wake, "check_token", token)
    command = Mock(return_value=RunResult(exit_code=1, output="", error="fixture private output", timed_out=True))
    monkeypatch.setattr(_wake, "run_command", command)
    warnings: list[str] = []

    assert not _wake.nudge(launch(tmp_path), "Read Post.", tmp_path, warnings.append)
    token.assert_called_once_with(login=False, timeout=14.5)
    assert command.call_args.kwargs["timeout"] == 11
    assert warnings == ["message saved; Codex nudge failed."]
