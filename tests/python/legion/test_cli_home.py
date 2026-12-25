from pathlib import Path
from unittest.mock import Mock

import pytest
from click.testing import CliRunner

from legion.cli import main
from legion.core._apply import Plan
from legion.core._generated import owner_shell_literal
from legion.core._home import resolve_directory, same_path, settings_path
from legion.core._settings_io import EMPTY
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.installation._update import Update
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores


@pytest.mark.parametrize(
    ("command", "boundary", "home_argument", "reply"),
    [
        ("", "cli._session_launch.launch_selected", "stores", 0),
        ("--guardian sample --account codex-a", "cli._session_launch.launch_selected", "stores", 0),
        ("--session abcd", "cli._session_launch.launch_selected", "stores", 0),
        ("install --dry-run", "services.lifecycle._install_plan.plan", 0, Plan("install")),
        ("update --dry-run", "services.lifecycle._install_plan.plan", 0, Plan("update")),
        ("update --check --json", "services.installation._update.get_update", 1, Update("1", "2", True)),
        ("uninstall --dry-run", "services.lifecycle._uninstall.uninstall", 0, 0),
        ("uninstall --purge --dry-run", "services.lifecycle._uninstall.uninstall", 0, 0),
        ("limits --json --id absent", None, 0, None),
        ("channel listen --channel sample --repo . --launch sample", "services.channels._listener.run", "home", 0),
        ("channel add --id sample --kind telegram --target sample --guardian sample", "services.channels._channel.add", 0, "added"),
        ("channel remove --id sample", "services.channels._channel.remove", 0, "removed"),
        ("channel check --kind telegram --account codex-a", "services.channels._channel.check", 0, ["checked"]),
        ("account models --id codex-a --list", "services.accounts._accounts.models", 0, ["models"]),
        ("account signin absent", None, 0, None),
        ("account add codex codex-a", "services.lifecycle._account_add.add_account", 0, 0),
        ("account add codex codex-a --provider foundry --endpoint https://example.invalid --list", "services.accounts._accounts.prepare_foundry", 0, ["deployments"]),
        ("account rename codex-a codex-b", "services.accounts._accounts.rename", 0, ["renamed"]),
        ("account remove codex-a", "services.accounts._remove.remove", 0, ["removed"]),
        ("remote deploy sample", "services.lifecycle._worker_deploy.remote_deploy", 0, 0),
        ("remote remove sample", "services.workers._setup.remove", 0, ["removed"]),
        ("tool install --tool git", "services.installation._tool_install.ToolInstaller", 0, Mock(install=Mock(return_value=0))),
        ("run --account codex-a", "services.accounts._launch.run_account", 2, 0),
    ],
)
@pytest.mark.parametrize("source", ["environment", "explicit", "default"])
def test_cli_uses_selected_home(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
    command: str,
    boundary: str | None,
    home_argument: int | str,
    reply: object,
) -> None:
    home = tmp_path / source if source != "default" else Path.home()
    arguments = []
    monkeypatch.delenv("LEGION_HOME", raising=False)
    if source == "environment":
        monkeypatch.setenv("LEGION_HOME", str(home))
    if source == "explicit":
        monkeypatch.setenv("LEGION_HOME", str(tmp_path / "other"))
        arguments = ["--home", str(home)]
    settings = settings_path(home)
    settings.parent.mkdir(parents=True)
    settings.write_text(EMPTY, encoding="utf-8")

    fake = Mock(return_value=reply)
    if boundary is not None:
        monkeypatch.setattr(f"legion.{boundary}", fake)

    result = CliRunner().invoke(main, [*arguments, *command.split()], catch_exceptions=False)
    if source != "default":
        assert not settings_path(Path.home()).exists()
    if boundary is None:
        assert result.exit_code == 1
        assert "unknown account" in result.output
        assert "absent" in result.output
        return

    assert result.exit_code == 0, result.output
    fake.assert_called_once()
    call = fake.call_args
    actual = call.args[home_argument] if isinstance(home_argument, int) else call.kwargs[home_argument]
    if isinstance(actual, Stores | GuardianStore | SessionStore):
        actual = actual.home
    assert isinstance(actual, Path)
    assert same_path(resolve_directory(actual), resolve_directory(home))
    for key in call.kwargs.keys() & {"owner_command", "legion"}:
        hint = "legion" if source == "default" else f"legion --home {owner_shell_literal(str(home))}"
        assert call.kwargs[key] == hint
