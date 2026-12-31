from pathlib import Path
from types import SimpleNamespace

import pytest
from launcher_fakes import (
    WINDOWS,
    agent,
    fake_cli,
    only_on_path,
    tool,
)
from settings_fakes import save_settings

from legion.services.accounts import _launchers
from legion.core._settings_models import Agent, PersonalisationSettings, ToolDescriptor

# The home name holds what shells and cmd.exe treat as syntax; every lookup must keep it literal.
HOME_NAME = "owner $(echo x) & 100%x'q"
windows_only = pytest.mark.skipif(not WINDOWS, reason="Windows file names")


@pytest.fixture
def home(tmp_path: Path, stock: Path) -> Path:
    # Every lookup test finds the stock CLI on a PATH of its own.
    assert stock.is_file()
    path = tmp_path / HOME_NAME
    path.mkdir()
    return path


@pytest.fixture
def stock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    command = fake_cli(tmp_path / "stock bin", "codex")
    only_on_path(monkeypatch, command.parent)
    monkeypatch.chdir(tmp_path)
    return command


def codex() -> ToolDescriptor:
    return tool("codex")


def test_target_is_the_agents_command_when_it_is_a_file(home: Path, tmp_path: Path) -> None:
    custom = fake_cli(tmp_path / "custom", "my-codex")
    assert _launchers.target(agent("codex-a", home / "a", command=str(custom)), codex(), home) == custom
    # '~/' means the legion home root.
    inside = fake_cli(home / "tools", "inside")
    assert _launchers.target(agent("codex-a", home / "a", command="~/tools/" + inside.name), codex(), home) == inside


def test_target_needs_the_owner_when_the_command_is_not_a_file(home: Path, tmp_path: Path) -> None:
    gone = tmp_path / "gone"
    with pytest.raises(_launchers.LauncherError, match=r"^account codex-a: its registered command does not exist; restore it or correct `command` in personalisation.json$"):
        _launchers.target(agent("codex-a", home / "a", command=str(gone)), codex(), home)


def test_a_missing_stock_cli_names_the_command_that_repairs_the_caller_case(home: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(_launchers.StockProgramMissingError, match=r"^codex is not installed; run legion --home .+ install$"):
        _launchers.target(agent("codex-a", home / "a"), codex(), home)
    with pytest.raises(_launchers.StockProgramMissingError, match=r"^codex is not installed; run legion --home .+ account add codex$"):
        _launchers.target(agent("codex-a", home / "a"), codex(), home, registered=False)
    monkeypatch.setattr(_launchers.Path, "home", lambda: home)
    with pytest.raises(_launchers.StockProgramMissingError, match=r"^codex is not installed; run legion install$"):
        _launchers.target(agent("codex-a", home / "a"), codex(), home)
    monkeypatch.setenv("LEGION_HOME", str(tmp_path / "other"))
    with pytest.raises(_launchers.StockProgramMissingError, match=r"^codex is not installed; run legion --home .+ install$"):
        _launchers.target(agent("codex-a", home / "a"), codex(), home)


def test_target_is_the_stock_command_without_a_command(home: Path, stock: Path) -> None:
    assert _launchers.target(agent("codex-a", home / "a"), codex(), home) == stock


def test_posix_stock_command_finds_copilot_in_path_or_the_user_bin(home: Path, stock: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_launchers, "sys", SimpleNamespace(platform="linux"), raising=False)
    monkeypatch.setattr(Path, "home", lambda: home)
    installed = fake_cli(stock.parent, "copilot", "COPILOT_HOME")
    local = fake_cli(home / ".local/bin", "copilot", "COPILOT_HOME")
    account = agent("copilot-a", home / "a", "copilot")
    descriptor = tool("copilot")
    assert _launchers.target(account, descriptor, home) == installed
    only_on_path(monkeypatch, home)
    assert _launchers.target(account, descriptor, home) == local


# shutil.which spells the extension as PATHEXT does (codex.CMD); the file is codex.cmd.
@windows_only
def test_target_keeps_the_file_name_as_it_is_on_disk(home: Path, stock: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    assert stock.name == "codex.cmd"
    assert _launchers.target(agent("codex-a", home / "a"), codex(), home).name == "codex.cmd"


def test_a_remote_account_is_refused_by_the_program_lookup(home: Path) -> None:
    remote = Agent.model_validate({"id": "codex-remote", "tool": "codex", "worker": "build-box"})
    save_settings(home, PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": [], "workers": [{"id": "build-box", "identity": "5b1e" * 8}]}))
    with pytest.raises(_launchers.LauncherError) as refusal:
        _launchers.target(remote, codex(), home)
    assert str(refusal.value) == "account codex-remote runs on worker build-box; only accounts on this machine lead or run directly."


def test_missing_antigravity_points_to_platform_instructions(home: Path) -> None:
    with pytest.raises(_launchers.LauncherError, match=r"https://antigravity\.google/docs/cli/overview"):
        _launchers.target(agent("agy-a", home / "a", "agy"), tool("agy"), home)
