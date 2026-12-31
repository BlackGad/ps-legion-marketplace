import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest
from app_fakes import make_link
from filelock import FileLock
from legion.core import _settings_io, _settings_models
from legion.core._home import settings_path
from legion.core._knowledge_index import knowledge_hub
from legion.core._settings_io import SCHEMA_URL, SettingsError
from legion.core._settings_models import PersonalisationSettings
from legion.services.accounts import _accounts
from legion.services.foundry import _discovery
from settings_fakes import save_settings

ACCOUNT = {"id": "claude-a", "tool": "claude", "configDir": "~/.claude"}
FOUNDRY = {
    "id": "claude-f",
    "tool": "claude",
    "configDir": "~/.claude-f",
    "provider": {"kind": "foundry", "endpoint": "https://example.cognitiveservices.azure.com", "default": "a", "deployments": [{"name": "a"}]},
}


def model(**changes: Any) -> PersonalisationSettings:
    data: dict[str, Any] = {"schemaVersion": 1, "agents": [ACCOUNT]}
    data.update(changes)
    return PersonalisationSettings.model_validate(data)


def write_settings(home: Path, data: dict[str, Any]) -> bytes:
    path = settings_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data).encode("utf-8")
    path.write_bytes(text)
    return text


@pytest.mark.parametrize("port", [None, 1023, 65536, True, "49152", 49152.5])
def test_service_port_requires_an_integer_in_range(tmp_path: Path, port: object) -> None:
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [], "service_port": port})
    with pytest.raises(SettingsError):
        _settings_io.load_unchecked(tmp_path)
    assert _settings_io.service_port(tmp_path) is None


@pytest.mark.parametrize("port", [None, 1024, 49152, 65535])
def test_service_port_can_be_automatic_or_an_integer_in_range(tmp_path: Path, port: int | None) -> None:
    data: dict[str, object] = {"schemaVersion": 1, "agents": []}
    if port is not None:
        data["service_port"] = port
    write_settings(tmp_path, data)
    assert _settings_io.load_unchecked(tmp_path).service_port == port


def folder_names(home: Path) -> list[str]:
    return sorted(path.name for path in settings_path(home).parent.iterdir())


@pytest.mark.parametrize("blocked", [False, True])
def test_save_keeps_only_the_latest_replaced_valid_settings(tmp_path: Path, blocked: bool) -> None:
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [], "knowledgeEnabled": False})
    backup = tmp_path / ".legion/backup"
    copy = backup / "personalisation.last-good.json"
    if blocked:
        backup.touch()
    with _settings_io.writer(tmp_path):
        _settings_io.save_locked(tmp_path, model())
        if not blocked:
            assert copy.read_bytes() == settings_path(tmp_path).read_bytes()
        _settings_io.save_locked(tmp_path, model(agents=[]))
    assert _settings_io.load(tmp_path).agents == []
    if not blocked:
        assert list(backup.iterdir()) == [copy]
        assert copy.read_bytes() == settings_path(tmp_path).read_bytes()


def test_load_without_settings_refuses(tmp_path: Path) -> None:
    with pytest.raises(SettingsError) as error:
        _settings_io.load(tmp_path)
    assert str(error.value) == f'No legion settings yet at "{tmp_path / ".legion/configuration/personalisation.json"}". Run legion account add <tool> to add an account.'


@pytest.mark.parametrize(
    ("account", "worker", "expected"),
    [
        (ACCOUNT, None, ("local", "local", None, None)),
        (FOUNDRY, None, ("local", "local", None, None)),
        (ACCOUNT, "local", ("local", "local", None, None)),
        (ACCOUNT, "container", ("container", "container", None, None)),
        ({"id": "codex-a", "tool": "codex"}, "office", ("office", "ssh", "office", "a" * 32)),
        ({"id": "codex-a", "tool": "codex"}, "ssh:office", ("office", "ssh", "office", "a" * 32)),
        ({"id": "codex-a", "tool": "codex"}, "ssh:local", ("ssh:local", "ssh", "local", "b" * 32)),
        ({"id": "codex-a", "tool": "codex"}, "ssh:container", ("ssh:container", "ssh", "container", "c" * 32)),
    ],
)
def test_load_resolves_worker_selectors(tmp_path: Path, account: dict[str, Any], worker: str | None, expected: tuple[str, str, str | None, str | None]) -> None:
    row = {**account, "worker": worker} if worker is not None else account
    write_settings(
        tmp_path,
        {
            "schemaVersion": 1,
            "agents": [row],
            "workers": [
                {"id": "office", "identity": "a" * 32},
                {"id": "local", "identity": "b" * 32},
                {"id": "container", "identity": "c" * 32},
            ],
        },
    )

    settings = _settings_io.load(tmp_path)
    assert settings.agents[0].worker == worker
    binding = _settings_models.resolve_worker(settings, settings.agents[0].worker)
    assert (binding.selector, binding.kind, binding.alias, binding.identity) == expected


def test_unknown_worker_refuses_resolution_and_load(tmp_path: Path) -> None:
    account = {"id": "codex-a", "tool": "codex", "worker": "ssh:missing"}
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [account]})
    with pytest.raises(SettingsError, match=r"Account codex-a \(agents\[0\]\) uses an unknown worker"):
        _settings_io.load(tmp_path)
    with pytest.raises(ValueError, match="unknown worker 'missing'"):
        _settings_models.resolve_worker(model(), "ssh:missing")


def test_settings_round_trip_with_a_stray_guardians_file(tmp_path: Path) -> None:
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [ACCOUNT]})
    stray = tmp_path / ".legion/guardians/stray.txt"
    stray.parent.mkdir()
    stray.write_text("keep me", encoding="utf-8")

    with _settings_io.writer(tmp_path):
        settings = _settings_io.load(tmp_path)
        assert settings == model()
        _settings_io.save_locked(tmp_path, settings.model_copy(update={"agents": []}))

    assert _settings_io.load(tmp_path) == model(agents=[])
    assert stray.read_text(encoding="utf-8") == "keep me"


def test_load_reads_a_bom_file(tmp_path: Path) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"schemaVersion": 1, "agents": [ACCOUNT]}).encode("utf-8"))
    assert _settings_io.load(tmp_path) == model()


def test_load_validates_the_same_snapshot_it_returns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [ACCOUNT]})
    original = _settings_io._validate.read_text
    reads = 0

    def changing_read(path: Path) -> str:
        nonlocal reads
        reads += 1
        if reads == 1:
            return original(path)
        return '{"schemaVersion":1,"agents":[],"unexpected":true}'

    monkeypatch.setattr(_settings_io._validate, "read_text", changing_read)
    assert _settings_io.load(tmp_path) == model()
    assert reads == 1


def test_load_refuses_a_broken_file_in_one_line(tmp_path: Path) -> None:
    write_settings(tmp_path, {"schemaVersion": 2, "agents": []})
    with pytest.raises(SettingsError) as error:
        _settings_io.load(tmp_path)
    assert "schemaVersion" in str(error.value)
    assert "\n" not in str(error.value)


def test_load_refuses_invalid_utf8_in_one_line(tmp_path: Path) -> None:
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xff")
    with pytest.raises(SettingsError) as error:
        _settings_io.load(tmp_path)
    assert str(error.value) == "Your settings are damaged. Run legion install to put them back."
    assert "\n" not in str(error.value)


def test_load_or_empty_starts_a_fresh_home_and_reads_an_existing_one(tmp_path: Path) -> None:
    assert _settings_io.load_or_empty(tmp_path) == PersonalisationSettings.model_validate({"schemaVersion": 1, "agents": []})
    assert not settings_path(tmp_path).exists()
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [ACCOUNT]})
    assert _settings_io.load_or_empty(tmp_path) == model()


def test_save_writes_indented_utf8_without_bom_and_a_final_newline(tmp_path: Path) -> None:
    save_settings(tmp_path, model(agents=[{**ACCOUNT, "configDir": "~/.claude-é"}]))
    data = settings_path(tmp_path).read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")
    assert b"\r" not in data
    assert data.endswith(b"}\n")
    assert '"configDir": "~/.claude-é"' in data.decode("utf-8")
    assert data.decode("utf-8").splitlines()[1] == '  "schemaVersion": 1,'
    assert _settings_io.load(tmp_path).agents[0].config_dir == "~/.claude-é"
    assert set(folder_names(tmp_path)) <= {"personalisation.json", "personalisation.json.lock"}
    assert "personalisation.json" in folder_names(tmp_path)
    assert not list(settings_path(tmp_path).parent.glob(".personalisation.json.*.tmp"))


def test_save_rewrites_a_present_schema_and_leaves_an_absent_one_out(tmp_path: Path) -> None:
    save_settings(tmp_path, model())
    assert "$schema" not in json.loads(settings_path(tmp_path).read_text(encoding="utf-8"))
    save_settings(tmp_path, model(**{"$schema": "../schemas/personalisation.schema.json"}))
    saved = json.loads(settings_path(tmp_path).read_text(encoding="utf-8"))
    assert saved["$schema"] == SCHEMA_URL


def test_save_follows_a_settings_symlink(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "managed.json"
    target.write_text('{"schemaVersion":1,"agents":[]}', encoding="utf-8")
    path = settings_path(tmp_path)
    path.parent.mkdir(parents=True)
    linked = True
    try:
        path.symlink_to(target)
    except (OSError, NotImplementedError):
        linked = False
        # Windows may deny file symlinks; exercise the resolved destination with an injected resolver.
        original_resolve = Path.resolve

        def resolve(candidate: Path, *args: Any, **kwargs: Any) -> Path:
            return target if candidate == path else original_resolve(candidate, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", resolve)
    save_settings(tmp_path, model())
    if linked:
        assert path.is_symlink()
    assert json.loads(target.read_text(encoding="utf-8"))["agents"] == [ACCOUNT]


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        (lambda: model(agents=[ACCOUNT, {**FOUNDRY, "provider": {**FOUNDRY["provider"], "default": "gone"}}]), "(agents[1]) provider.default: does not match a deployment"),
    ],
    ids=["Foundry provider"],
)
def test_save_writes_nothing_when_a_check_fails(tmp_path: Path, settings: Any, message: str) -> None:
    before = write_settings(tmp_path, {"schemaVersion": 1, "agents": [ACCOUNT]})
    with pytest.raises(SettingsError) as error:
        save_settings(tmp_path, settings())
    assert message in str(error.value)
    assert settings_path(tmp_path).read_bytes() == before
    assert not list(settings_path(tmp_path).parent.glob(".personalisation.json.*.tmp"))


def test_save_refuses_a_model_that_breaks_the_schema(tmp_path: Path) -> None:
    before = write_settings(tmp_path, {"schemaVersion": 1, "agents": [ACCOUNT]})
    broken = model()
    broken.agents[0].config_dir = ""
    with pytest.raises(SettingsError, match=r"agents\[0\]\.configDir"):
        save_settings(tmp_path, broken)
    assert settings_path(tmp_path).read_bytes() == before


def test_save_preserves_non_windows_permission_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_settings(tmp_path, {"schemaVersion": 1, "agents": []})

    def denied(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(13, "temporary directory denies creation")

    monkeypatch.setattr("tempfile.NamedTemporaryFile", denied)
    with pytest.raises(SettingsError, match="temporary directory denies creation"):
        save_settings(tmp_path, model())


def test_save_reports_replace_and_cleanup_failures_together(tmp_path: Path) -> None:
    before = write_settings(tmp_path, {"schemaVersion": 1, "agents": []})
    real_unlink = Path.unlink
    real_replace = Path.replace
    temp: Path | None = None

    def held(source: Path, target: Path) -> Path:
        nonlocal temp
        if target != settings_path(tmp_path):
            return real_replace(source, target)
        temp = source
        error = OSError("replacement denied")
        patch.setattr(error, "winerror", 32, raising=False)
        error.filename2 = str(target)
        raise error

    def cleanup_denied(path: Path, *, missing_ok: bool = False) -> None:
        # Only the failed replacement's temp file is denied; filelock may unlink its own probes.
        if path == temp:
            raise PermissionError("cleanup denied")
        real_unlink(path, missing_ok=missing_ok)

    with pytest.MonkeyPatch.context() as patch:
        # Exercise named lock probes on Linux too; macOS has no O_TMPFILE.
        patch.delattr(os, "O_TMPFILE", raising=False)
        patch.setattr(Path, "unlink", cleanup_denied)
        patch.setattr(Path, "replace", held)
        with pytest.raises(SettingsError) as failure:
            save_settings(tmp_path, model())
    assert str(failure.value) == "legion settings are in use by another program; close it and run the command again; cleanup failed: cleanup denied"
    assert settings_path(tmp_path).read_bytes() == before
    assert temp is not None
    assert temp.is_file()


@pytest.mark.parametrize("winerror", [5, 32])
@pytest.mark.usefixtures("no_file_retry_delay")
def test_save_handles_windows_replace_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, winerror: int) -> None:
    before = write_settings(tmp_path, {"schemaVersion": 1, "agents": []})
    real_replace = os.replace

    def held(source: Path, target: Path) -> None:
        if target != settings_path(tmp_path):
            real_replace(source, target)
            return
        assert source.parent == target.parent == settings_path(tmp_path).parent
        assert json.loads(source.read_text(encoding="utf-8"))["agents"] == [ACCOUNT]
        error = PermissionError("file is held\nby another program")
        monkeypatch.setattr(error, "winerror", winerror, raising=False)
        error.filename2 = str(target)
        raise error

    monkeypatch.setattr(os, "replace", held)
    with pytest.raises(SettingsError, match=r"^legion settings are in use by another program; close it and run the command again$"):
        save_settings(tmp_path, model())
    assert settings_path(tmp_path).read_bytes() == before
    assert set(folder_names(tmp_path)) <= {"personalisation.json", "personalisation.json.lock"}
    assert "personalisation.json" in folder_names(tmp_path)
    assert not list(settings_path(tmp_path).parent.glob(".personalisation.json.*.tmp"))


def test_writer_refuses_lock_setup_permission_failure_in_one_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [ACCOUNT]})
    parent = settings_path(tmp_path).parent
    real_mkdir = Path.mkdir

    def denied(path: Path, *args: Any, **kwargs: Any) -> None:
        if path == parent:
            raise PermissionError("permission\n denied")
        real_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", denied)
    with pytest.raises(SettingsError) as error, _settings_io.writer(tmp_path):
        pass
    assert str(error.value) == "permission denied"


def test_writer_refuses_lock_open_permission_failure_in_one_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [ACCOUNT]})

    def denied(path: str, timeout: int) -> None:
        assert path.endswith("personalisation.json.lock")
        assert timeout == 30
        raise PermissionError("lock\n denied")

    monkeypatch.setattr(_settings_io, "FileLock", denied)
    with pytest.raises(SettingsError) as error, _settings_io.writer(tmp_path):
        pass
    assert str(error.value) == "lock denied"


def test_writer_leaves_fresh_home_untouched_when_settings_are_missing(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="No legion settings yet"), _settings_io.writer(tmp_path):
        _settings_io.load(tmp_path)
    assert not (tmp_path / ".legion").exists()


def test_models_list_does_not_wait_for_settings_writer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write_settings(tmp_path, {"schemaVersion": 1, "agents": [FOUNDRY]})
    discovery = _discovery.FoundryDiscovery(source="management", error="", deployments=[])
    monkeypatch.setattr(_discovery, "discover", lambda *_args: discovery)
    with FileLock(str(settings_path(tmp_path)) + ".lock", timeout=0):
        lines = _accounts.models(tmp_path, "claude-f", [], None, None, False, True)
    assert '"deployments"' in lines[0]


OLD_SETTINGS = b'{"schemaVersion":1,"agents":[],"channels":{"old":true},"knowledgeEnabled":true,"finished_letter_days":11}'


def older_settings(home: Path, data: bytes = OLD_SETTINGS) -> Path:
    path = settings_path(home)
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    return path


@pytest.mark.parametrize("value", [False, True])
def test_repair_retires_either_story_setting_once(tmp_path: Path, value: bool) -> None:
    original = json.dumps({"schemaVersion": 1, "agents": [], "guardian_story": value}).encode()
    path = older_settings(tmp_path, original)
    assert _settings_io.repair_home(tmp_path) == ("The Guardian story is now always on. Legion removed the old option and kept a copy.",)
    assert "guardian_story" not in json.loads(path.read_bytes())
    [copy] = (tmp_path / ".legion/backup").glob("*-personalisation.json")
    assert copy.read_bytes() == original
    assert _settings_io.repair_home(tmp_path) == ()


@pytest.mark.parametrize("blocked", [False, True])
def test_ordinary_save_keeps_a_copy_or_keeps_the_retired_setting(tmp_path: Path, capsys: pytest.CaptureFixture[str], blocked: bool) -> None:
    path = older_settings(tmp_path)
    backup = tmp_path / ".legion/backup"
    if blocked:
        backup.touch()
    if os.name != "nt":
        path.chmod(0o640)
    with _settings_io.writer(tmp_path):
        settings = _settings_io.load(tmp_path)
        _settings_io.save_locked(tmp_path, settings.model_copy(update={"finished_letter_days": 12}))

    saved = json.loads(path.read_bytes())
    assert saved["finished_letter_days"] == 12
    if blocked:
        assert saved["channels"] == {"old": True}
        assert capsys.readouterr().err == ""
    else:
        assert "channels" not in saved
        [copy] = backup.glob("*-personalisation.json")
        assert copy.read_bytes() == OLD_SETTINGS
        assert "Legion removed the old channel settings and kept a copy." in capsys.readouterr().err
        if os.name != "nt":
            assert stat.S_IMODE(copy.stat().st_mode) == 0o600
            assert stat.S_IMODE(backup.stat().st_mode) == 0o700


@pytest.mark.parametrize("linked", ["settings", "backup"])
def test_linked_paths_keep_retired_settings_but_reads_work(tmp_path: Path, linked: str) -> None:
    home = tmp_path / "home"
    path = older_settings(home)
    outside = tmp_path / "outside"
    if linked == "settings":
        path.parent.rename(outside)
        make_link(path.parent, outside)
    else:
        outside.mkdir()
        make_link(home / ".legion/backup", outside)
    hub = home / ".legion/knowledge"
    hub.mkdir()
    pointer = home / ".config/llm-wiki/config.json"
    pointer.parent.mkdir(parents=True)
    pointer.write_text("{}", encoding="utf-8")

    assert _settings_io.repair_home(home) == ()
    assert path.read_bytes() == OLD_SETTINGS
    assert _settings_io.finished_letter_days(home) == 11
    assert knowledge_hub(str(home)) == hub
    if linked == "backup":
        assert list(outside.iterdir()) == []


def test_a_busy_writer_keeps_the_retired_setting_until_the_next_command(tmp_path: Path) -> None:
    path = older_settings(tmp_path)
    with _settings_io.writer(tmp_path):
        assert _settings_io.repair_home(tmp_path) == ()
        assert path.read_bytes() == OLD_SETTINGS
    assert _settings_io.repair_home(tmp_path)
    assert "channels" not in json.loads(path.read_bytes())


def test_a_duplicate_retired_key_is_still_invalid(tmp_path: Path) -> None:
    original = b'{"schemaVersion":1,"agents":[],"channels":[],"channels":null}'
    path = older_settings(tmp_path, original)
    assert _settings_io.repair_home(tmp_path) == ()
    with pytest.raises(_settings_io.SettingsError, match="Your settings are damaged"):
        _settings_io.load(tmp_path)
    assert path.read_bytes() == original
    assert not (tmp_path / ".legion/backup").exists()
