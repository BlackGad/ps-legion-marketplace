import builtins
import io
import json
import os
import stat
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest
from cli_runner import run

from legion.services.channels import _channel
from legion.core import _validate
from legion.core._home import create_guardian, settings_path

if sys.platform == "win32":
    import _winapi

SETUP = "run /telegram:configure in that session"


@pytest.fixture(autouse=True)
def isolated_lookup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", str(tmp_path / "empty-bin"))
    if sys.platform == "win32":
        monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")


@pytest.fixture
def home(tmp_path: Path) -> Path:
    (tmp_path / "claude1-config").mkdir()
    create_guardian(tmp_path, "keeper", "# Keeper")
    create_guardian(tmp_path, "other", "# Other")
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    agents = [
        {"id": "claude1", "tool": "claude", "configDir": str(tmp_path / "claude1-config")},
        {"id": "codex1", "tool": "codex", "configDir": "~/codex1-config"},
        {"id": "copilot1", "tool": "copilot", "configDir": "~/copilot1-config"},
        {
            "id": "claude-foundry",
            "tool": "claude",
            "configDir": "~/f-config",
            "provider": {"kind": "foundry", "endpoint": "https://example.cognitiveservices.azure.com", "default": "a", "deployments": [{"name": "a"}]},
        },
    ]
    path.write_text(json.dumps({"schemaVersion": 1, "agents": agents, "channels": []}), encoding="utf-8")
    return tmp_path


def legion(home: Path, *words: str) -> int:
    return run(["--home", str(home), "channel", *words])


def add_words(target: str = "123", guardian: str = "keeper", *, channel_id: str = "my-telegram", kind: str = "telegram") -> list[str]:
    return ["add", "--id", channel_id, "--kind", kind, "--target", target, "--guardian", guardian]


def saved_channels(home: Path) -> list[dict[str, Any]]:
    return json.loads(settings_path(home).read_text(encoding="utf-8"))["channels"]


def test_add_binds_a_guardian_and_a_repeat_skips(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, *add_words()) == 0
    assert capsys.readouterr().out == "added: channel my-telegram\n"
    assert saved_channels(home) == [{"id": "my-telegram", "kind": "telegram", "target": "123", "guardian": "keeper"}]
    before = settings_path(home).read_bytes()
    assert legion(home, *add_words()) == 0
    assert capsys.readouterr().out == "skip: channel my-telegram (already done)\n"
    assert settings_path(home).read_bytes() == before


@pytest.mark.parametrize(
    ("words", "message"),
    [
        (add_words(channel_id="Bad_Id"), "id 'Bad_Id' must match ^[a-z][a-z0-9-]*$"),
        (add_words(kind="pigeon"), "unknown channel kind 'pigeon'"),
    ],
)
def test_add_refusals_print_one_line_and_change_nothing(home: Path, capsys: pytest.CaptureFixture[str], words: list[str], message: str) -> None:
    before = settings_path(home).read_bytes()
    assert legion(home, *words) == 1
    output = capsys.readouterr()
    assert (output.out, output.err) == ("", message + "\n")
    assert settings_path(home).read_bytes() == before


def test_add_refuses_a_second_row_of_the_kind_for_the_guardian(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, *add_words()) == 0
    capsys.readouterr()
    before = settings_path(home).read_bytes()
    assert legion(home, *add_words(channel_id="second")) == 1
    assert capsys.readouterr().err.splitlines() == ["channel 'second': Guardian keeper already owns telegram channel 'my-telegram'"]
    assert settings_path(home).read_bytes() == before


@pytest.mark.parametrize("linked", [False, True])
def test_add_checks_only_the_requested_guardian_profile(home: Path, capsys: pytest.CaptureFixture[str], linked: bool) -> None:
    assert legion(home, *add_words()) == 0
    owner = home / ".legion/guardians/keeper"
    if linked:
        outside = home / "outside"
        owner.rename(outside)
        if sys.platform == "win32":
            _winapi.CreateJunction(str(outside), str(owner))
        else:
            owner.symlink_to(outside, target_is_directory=True)
    else:
        (owner / "profile.md").unlink()
    assert legion(home, *add_words(guardian="other", channel_id="second")) == 0
    capsys.readouterr()
    before = settings_path(home).read_bytes()
    assert legion(home, *add_words()) == 1
    assert capsys.readouterr().err.splitlines() == ["Guardian keeper does not exist"]
    assert settings_path(home).read_bytes() == before


def test_conflicting_add_refuses_and_absent_remove_skips(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, *add_words()) == 0
    capsys.readouterr()
    before = settings_path(home).read_bytes()
    for words in (add_words("999"), add_words(guardian="other")):
        assert legion(home, *words) == 1
        assert capsys.readouterr().err == "channel my-telegram exists with other values; remove it first\n"
    assert settings_path(home).read_bytes() == before
    assert legion(home, "remove", "--id", "my-telegram") == 0
    assert capsys.readouterr().out == "removed: channel my-telegram\n"
    assert saved_channels(home) == []
    before = settings_path(home).read_bytes()
    assert legion(home, "remove", "--id", "my-telegram") == 0
    assert capsys.readouterr().out == "skip: channel remove my-telegram (already done)\n"
    assert settings_path(home).read_bytes() == before


def test_remove_repairs_a_stale_binding_and_keeps_others(home: Path) -> None:
    path = settings_path(home)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["channels"] = [
        {"id": "stale", "kind": "gone", "target": "1", "guardian": "keeper"},
        {"id": "valid", "kind": "telegram", "target": "2", "guardian": "other"},
    ]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert _channel.remove(home, "stale") == "removed: channel stale"
    assert saved_channels(home) == [data["channels"][1]]


@pytest.mark.parametrize("words", [["add", "--kind", "telegram"], ["remove", "my-telegram"], ["check", "--account", "claude1"]], ids=["add", "remove", "check"])
def test_ids_and_kinds_are_named_options(home: Path, words: list[str]) -> None:
    assert legion(home, *words) == 2


@pytest.mark.parametrize("words", [add_words(), ["remove", "--id", "my-telegram"], ["check", "--kind", "telegram", "--account", "claude1"]], ids=["add", "remove", "check"])
def test_verbs_without_settings_refuse(tmp_path: Path, capsys: pytest.CaptureFixture[str], words: list[str]) -> None:
    assert legion(tmp_path, *words) == 1
    assert capsys.readouterr().err == f'No legion settings yet at "{tmp_path / ".legion/configuration/personalisation.json"}". Run legion add <tool> to add an account.\n'
    assert not settings_path(tmp_path).exists()


def fake_bun(folder: Path) -> Path:
    folder.mkdir()
    path = folder / ("bun.cmd" if sys.platform == "win32" else "bun")
    path.write_text("@exit /b 99\r\n" if sys.platform == "win32" else "#!/bin/sh\nexit 99\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_check_reports_bun_and_each_account_plugin(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bun = fake_bun(home / "fake-bin")
    monkeypatch.setenv("PATH", str(bun.parent))
    assert _channel.check(home, "telegram", ["claude1", "codex1", "copilot1"]) == [
        "bun        found",
        "claude1    telegram plugin not found",
        "codex1     telegram plugin not needed",
        "copilot1   not supported (telegram supports: claude, codex)",
    ]
    (home / "claude1-config/plugins/cache/claude-plugins-official/telegram").mkdir(parents=True)
    bun.unlink()
    assert _channel.check(home, "telegram", ["claude1"]) == ["bun        not found", "claude1    telegram plugin found"]


def test_check_refuses_an_unknown_account(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert legion(home, "check", "--kind", "telegram", "--account", "nobody") == 1
    assert capsys.readouterr().err == "unknown account 'nobody'\n"


@pytest.mark.parametrize("words", [add_words("1", "missing\naccount"), add_words(channel_id="bad\nid")], ids=["guardian", "id"])
def test_refusal_flattens_line_breaks(home: Path, capsys: pytest.CaptureFixture[str], words: list[str]) -> None:
    assert legion(home, *words) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert len(output.err.splitlines()) == 1


def test_write_failure_prints_one_stderr_line_and_preserves_settings(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    before = settings_path(home).read_bytes()

    def fail_replace(_source: object, _target: object) -> None:
        raise OSError("disk write failed\ntry again")

    monkeypatch.setattr(os, "replace", fail_replace)
    assert legion(home, *add_words()) == 1
    output = capsys.readouterr()
    assert (output.out, output.err) == ("", "disk write failed try again\n")
    assert settings_path(home).read_bytes() == before
    names = {path.name for path in settings_path(home).parent.iterdir()}
    assert names <= {"personalisation.json", "personalisation.json.lock"}
    if sys.platform != "win32":
        assert "personalisation.json.lock" in names
    assert not list(settings_path(home).parent.glob(".personalisation.json.*.tmp"))


# Any open of the token file fails the test; existence checks only stat it.
def guard_token_file(monkeypatch: pytest.MonkeyPatch, token: Path) -> None:
    def refuse(path: object) -> None:
        if isinstance(path, (str, os.PathLike)) and Path(path).absolute() == token:
            pytest.fail("the token file was opened")

    real_open, real_os_open = builtins.open, os.open

    def guarded_open(file: Any, *args: Any, **kwargs: Any) -> Any:
        refuse(file)
        return real_open(file, *args, **kwargs)

    def guarded_os_open(path: Any, *args: Any, **kwargs: Any) -> int:
        refuse(path)
        return real_os_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", guarded_open)
    monkeypatch.setattr(io, "open", guarded_open)
    monkeypatch.setattr(os, "open", guarded_os_open)


def test_check_reports_each_bot_folder_without_opening_the_token(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("PATH", str(home / "empty"))
    assert legion(home, *add_words()) == 0
    capsys.readouterr()
    folder = home / ".legion/channels/telegram/my-telegram"
    token = folder / ".env"
    missing = f"my-telegram bot folder: missing token ({SETUP})"
    assert _channel.check(home, "telegram", ["claude1"])[-1] == missing
    folder.mkdir(parents=True)
    assert _channel.check(home, "telegram", ["claude1"])[-1] == missing
    token.write_bytes(b"fixture")
    guard_token_file(monkeypatch, token)
    assert legion(home, "check", "--kind", "telegram", "--account", "claude1") == 0
    output = capsys.readouterr().out
    assert output.splitlines()[-1] == "my-telegram bot folder: ready"
    assert "fixture" not in output


def test_check_reports_bot_folder_per_row_from_requested_account_tools(home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    plugin = home / "plugin"
    for name in ("tool.json", "channel.json"):
        for source in (_validate.PLUGIN_ROOT / "skills").glob(f"legion-*/{name}"):
            dest = plugin / "skills" / source.parent.name / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
    path = plugin / "skills/legion-telegram/channel.json"
    descriptor = json.loads(path.read_text(encoding="utf-8"))
    descriptor["state"]["codex"].update(tokenFile="configured", setup="set up the fixture")
    path.write_text(json.dumps(descriptor), encoding="utf-8")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", plugin)
    settings = settings_path(home)
    data = json.loads(settings.read_text(encoding="utf-8"))
    data["channels"] = [{"id": "main", "kind": "telegram", "target": "1", "guardian": "keeper"}]
    settings.write_text(json.dumps(data), encoding="utf-8")
    folder = home / ".legion/channels/telegram/main"
    folder.mkdir(parents=True)
    token = folder / "configured"
    token.touch()
    guard_token_file(monkeypatch, token)
    words = ["check", "--kind", "telegram", "--account", "copilot1"]
    assert legion(home, *words, "--account", "codex1", "--account", "claude1") == 0
    assert capsys.readouterr().out.splitlines()[-1] == "main       bot folder: ready"
    assert legion(home, *words, "--account", "claude1", "--account", "codex1") == 0
    assert capsys.readouterr().out.splitlines()[-1] == f"main       bot folder: missing token ({SETUP})"
