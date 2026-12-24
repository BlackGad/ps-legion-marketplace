import stat
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from legion.core import _settings_io
from legion.core._atomic_write import FileChangedError
from legion.core._home import settings_path
from legion.services.channels._overseer import new_guardian_id
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_delete import delete_guardian, guardian_channel_links
from legion.services.guardians._guardian_store import (
    create_guardian,
    edit_guardian,
    list_guardians,
    read_guardian,
    read_guardian_text,
    save_guardian_text,
)
from legion.services.guardians._guardian_text import GuardianTextField
from legion.services.sessions._session_handoff import save_handoff
from legion.services.sessions._session_store import (
    create_session,
    read_session,
    save_thread,
    sessions_folder,
)


def test_edit_guardian_keeps_its_id_and_at_least_one_duty(tmp_path: Path) -> None:
    guardian = Guardian("river", "River", ["Build the shop"])
    create_guardian(tmp_path, guardian, "Character")
    updated = edit_guardian(tmp_path, "river", lambda current: replace(current, name="Harbor", duties=["Review changes", "Write guides"]))
    assert updated == read_guardian(tmp_path, "river") == Guardian("river", "Harbor", ["Review changes", "Write guides"])
    with pytest.raises(ValueError, match="ID cannot be changed"):
        edit_guardian(tmp_path, "river", lambda current: replace(current, id="stone"))
    with pytest.raises(ValueError, match="at least one duty"):
        edit_guardian(tmp_path, "river", lambda current: replace(current, duties=[]))
    edit_guardian(tmp_path, "river", lambda current: replace(current, duties=["Write guides"]))
    assert read_guardian(tmp_path, "river") == Guardian("river", "Harbor", ["Write guides"])


def test_changes_guardian_record_without_profile(tmp_path: Path) -> None:
    guardian = Guardian("river", "River", ["Review"])
    profile = create_guardian(tmp_path, guardian, "Character")
    profile.unlink()

    edit_guardian(tmp_path, "river", lambda current: replace(current, name="Harbor", duties=["Write"]))

    assert read_guardian(tmp_path, "river") == Guardian("river", "Harbor", ["Write"])
    assert not profile.exists()


def test_edit_guardian_reloads_a_changed_record(tmp_path: Path) -> None:
    create_guardian(tmp_path, Guardian("river", "River", ["Review"]), "Character")

    def rename(current: Guardian) -> Guardian:
        if current.duties == ["Review"]:
            edit_guardian(tmp_path, "river", lambda fresh: replace(fresh, duties=["Review", "Write"]))
        return replace(current, name="Harbor")

    assert edit_guardian(tmp_path, "river", rename) == Guardian("river", "Harbor", ["Review", "Write"])
    assert read_guardian(tmp_path, "river") == Guardian("river", "Harbor", ["Review", "Write"])


@pytest.mark.parametrize("field", ["profile.md", "notes.md"])
def test_save_guardian_text_keeps_a_newer_edit(tmp_path: Path, field: GuardianTextField) -> None:
    profile = create_guardian(tmp_path, Guardian("river", "River", ["Developer"]), "Character")
    old = read_guardian_text(tmp_path, "river", field)
    assert old.text == ("Character" if field == "profile.md" else "")
    profile.with_name(field).write_bytes(b"Newer\r\n")
    with pytest.raises(FileChangedError, match="changed meanwhile"):
        save_guardian_text(tmp_path, "river", field, "My edit", tag=old.tag)
    assert profile.with_name(field).read_bytes() == b"Newer\r\n"
    current = read_guardian_text(tmp_path, "river", field)
    save_guardian_text(tmp_path, "river", field, "My edit\n", tag=current.tag)
    assert read_guardian_text(tmp_path, "river", field).text == "My edit\n"


def test_delete_guardian_can_finish_after_a_settings_failure(tmp_path: Path) -> None:
    guardian = Guardian("river", "River", ["Developer"])
    profile = create_guardian(tmp_path, guardian, "Character")
    create_guardian(tmp_path, Guardian("stone", "Stone", ["Review"]), "Character")
    own = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    peer = create_session(tmp_path, "stone", "codex", "codex-a", tmp_path)
    save_thread(tmp_path, own.id, "conversation-a")
    handoff = sessions_folder(tmp_path) / own.id / "handoff.md"
    handoff.write_text("## Now\nWork to resume.", encoding="utf-8")
    settings = settings_path(tmp_path)
    settings.parent.mkdir()
    settings.write_text(
        '{"schemaVersion":1,"agents":[],"channels":[{"id":"river-bot","kind":"telegram","target":"123","guardian":"river"},{"id":"stone-bot","kind":"telegram","target":"456","guardian":"stone"}]}',
        encoding="utf-8",
    )
    assert guardian_channel_links(tmp_path, "river") == ["river-bot"]
    valid = settings.read_bytes()
    settings.write_text("bad settings", encoding="utf-8")
    with pytest.raises(_settings_io.SettingsError):
        delete_guardian(tmp_path, "river")
    assert list_guardians(tmp_path).guardians["river"] == guardian
    with pytest.raises(ValueError, match="already exists"):
        create_guardian(tmp_path, guardian, "Replacement")
    settings.write_bytes(valid)
    if sys.platform == "win32":
        handoff.chmod(stat.S_IREAD)
    assert delete_guardian(tmp_path, "river") == "deleted: Guardian river"
    assert delete_guardian(tmp_path, "river") == "skip: Guardian river (already done)"
    assert list(profile.parent.iterdir()) == []
    assert list_guardians(tmp_path).problems == {}
    assert new_guardian_id(tmp_path, "River") == "river-2"
    assert list((sessions_folder(tmp_path) / own.id).iterdir()) == []
    with pytest.raises(ValueError, match="missing or unreadable"):
        read_session(tmp_path, own.id)
    assert read_session(tmp_path, peer.id).guardian == "stone"
    assert [link.id for link in _settings_io.load(tmp_path).channels] == ["stone-bot"]
    save_thread(tmp_path, own.id, "late-conversation")
    with pytest.raises(FileChangedError):
        save_handoff(tmp_path, own.id, "## Now\nMore work.")
    assert list((sessions_folder(tmp_path) / own.id).iterdir()) == []


def test_delete_guardian_leaves_an_unreadable_peer_session_alone(tmp_path: Path) -> None:
    profile = create_guardian(tmp_path, Guardian("river", "River", ["Developer"]), "Character")
    create_guardian(tmp_path, Guardian("stone", "Stone", ["Review"]), "Character")
    own = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    peer = create_session(tmp_path, "stone", "codex", "codex-a", tmp_path)
    broken = sessions_folder(tmp_path) / peer.id / "session.json"
    broken.write_bytes(b"bad record")

    assert delete_guardian(tmp_path, "river") == "deleted: Guardian river"
    assert list(profile.parent.iterdir()) == []
    assert list((sessions_folder(tmp_path) / own.id).iterdir()) == []
    assert broken.read_bytes() == b"bad record"


def test_delete_guardian_clears_files_written_after_deletion(tmp_path: Path) -> None:
    profile = create_guardian(tmp_path, Guardian("river", "River", ["Developer"]), "Character")
    delete_guardian(tmp_path, "river")
    profile.parent.mkdir(exist_ok=True)
    profile.with_name("notes.md").write_bytes(b"late notes")

    assert delete_guardian(tmp_path, "river") == "deleted: Guardian river"
    assert list(profile.parent.iterdir()) == []
    assert list_guardians(tmp_path).problems == {}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing prevents deletion")
def test_delete_guardian_names_the_open_file_and_keeps_the_profile(tmp_path: Path) -> None:
    guardian = Guardian("river", "River", ["Developer"])
    profile = create_guardian(tmp_path, guardian, "Character")
    with profile.with_name("notes.md").open("rb"):
        with pytest.raises(ValueError, match=r"^Close notes\.md and try deleting again\.$"):
            delete_guardian(tmp_path, "river")
        assert "river" in list_guardians(tmp_path).guardians
    assert delete_guardian(tmp_path, "river") == "deleted: Guardian river"
    assert list(profile.parent.iterdir()) == []


@pytest.mark.parametrize("field", ["profile.md", "notes.md"])
def test_save_guardian_text_preserves_bom_and_crlf(tmp_path: Path, field: GuardianTextField) -> None:
    path = create_guardian(tmp_path, Guardian("river", "River", ["Developer"]), "Character").with_name(field)
    original = b"\xef\xbb\xbfone\r\ntwo\r\n"
    path.write_bytes(original)
    current = read_guardian_text(tmp_path, "river", field)
    assert current.text == "one\ntwo\n"

    save_guardian_text(tmp_path, "river", field, current.text, tag=current.tag)
    assert path.read_bytes() == original
    save_guardian_text(tmp_path, "river", field, "one\nthree\n", tag=current.tag)
    assert path.read_bytes() == b"\xef\xbb\xbfone\r\nthree\r\n"
