import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from launcher_fakes import fake_cli, only_on_path

from legion.cli import main
from legion.core._home import settings_path
from legion.core._settings_io import SettingsError, load
from legion.core._settings_models import PersonalisationSettings
from legion.core._skill_limits import load_skill
from legion.core._validate import settings_issues


def test_desktop_account_keeps_the_stock_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    fake_cli(tmp_path / "bin", "claude", "CLAUDE_CONFIG_DIR")
    only_on_path(monkeypatch, tmp_path / "bin")
    desktop = load_skill("claude-desktop", "plan.py")
    monkeypatch.setattr(desktop, "check_install", lambda: None)
    profile = tmp_path / ".claude"
    profile.mkdir()
    settings = profile / "settings.json"
    settings.write_text("{}", encoding="utf-8")
    runner = CliRunner()
    args = ["account", "add", "claude-desktop", "--yes"]
    assert "Claude Desktop" in runner.invoke(main, ["account", "add"]).output
    assert "Claude Desktop" not in runner.invoke(main, ["account", "add", "--container", "default"]).output
    assert "Claude Desktop" not in runner.invoke(main, ["--home", str(tmp_path / "other"), "account", "add"]).output
    first = runner.invoke(main, args)
    assert first.exit_code == 0, first.output
    [account] = load(tmp_path).agents
    assert (account.tool, account.config_dir) == ("claude-desktop", "~/.claude")
    assert "Open Claude Desktop and sign in there." in first.output
    assert not (tmp_path / ".legion" / "agents" / account.id).exists()
    assert "already done" in runner.invoke(main, args).output
    listing = runner.invoke(main, ["account", "list"])
    assert "Claude Desktop" in listing.output
    assert "sign-in unknown" in listing.output
    assert "sign in there" in runner.invoke(main, ["account", "signin", account.id]).output
    assert "legion pick" in runner.invoke(main, ["run", "--account", account.id]).output
    limits = runner.invoke(main, ["limits", "--json", "--id", account.id])
    assert limits.exit_code == 0, limits.output
    assert json.loads(limits.stdout)["data"][0]["state"] == "unknown"
    removed = runner.invoke(main, ["account", "remove", account.id])
    assert removed.exit_code == 0, removed.output
    assert list(profile.iterdir()) == [settings]
    assert settings.read_text(encoding="utf-8") == "{}"


def test_desktop_add_requires_the_app_and_stock_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("LEGION_HOME", str(tmp_path))
    only_on_path(monkeypatch, tmp_path)
    desktop = load_skill("claude-desktop", "plan.py")
    runner = CliRunner()
    args = ["account", "add", "claude-desktop", "--yes"]
    with monkeypatch.context() as platform:
        platform.setattr(desktop, "check_install", lambda: "Install the app first.")
        assert "Install the app first." in runner.invoke(main, args).output
    monkeypatch.setattr(desktop, "check_install", lambda: None)
    assert "legion tool install --tool claude" in runner.invoke(main, args).output
    assert not (tmp_path / ".claude").exists()


@pytest.mark.parametrize(
    ("extra", "problem"),
    [
        ({"configDir": "~/another-profile"}, "must use its default profile"),
        ({"command": "~/another-command"}, "must use its default profile"),
        ({"worker": "container"}, "uses one local account"),
        ({"id": "another-desktop"}, "duplicates the fixed account"),
    ],
)
def test_desktop_settings_refuse_a_second_profile_or_placement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra: dict[str, str], problem: str) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    row = {"id": "desktop", "tool": "claude-desktop", "configDir": "~/.claude"}
    rows = [row, row | extra] if "id" in extra else [row | extra]
    settings = PersonalisationSettings.model_validate({"schemaVersion": 1, "channels": [], "agents": rows})
    assert any(problem in issue for issue in settings_issues(settings))


def test_desktop_settings_refuse_a_non_default_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    other = tmp_path / "other"
    path = settings_path(other)
    path.parent.mkdir(parents=True)
    path.write_text('{"schemaVersion":1,"channels":[],"agents":[{"id":"desktop","tool":"claude-desktop","configDir":"~/.claude"}]}', encoding="utf-8")
    with pytest.raises(SettingsError, match="requires Legion's default home"):
        load(other)
