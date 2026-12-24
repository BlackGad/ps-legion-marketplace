import stat
import sys
from dataclasses import replace
from functools import partial
from pathlib import Path

import pytest
from legion.core import _settings_io
from legion.core._atomic_write import FileChangedError
from legion.core._home import settings_path
from legion.services.channels._channel import remove as remove_channel
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._guardian_text import GuardianTextField
from legion.services.sessions._session_store import SessionStore


def test_edit_guardian_keeps_its_id_and_at_least_one_duty(tmp_path: Path) -> None:
    guardian = Guardian("river", "River", ["Build the shop"])
    GuardianStore(tmp_path).create_guardian(guardian, "Character")
    updated = GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, name="Harbor", duties=["Review changes", "Write guides"]))
    assert updated == GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "Harbor", ["Review changes", "Write guides"])
    with pytest.raises(ValueError, match="ID cannot be changed"):
        GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, id="stone"))
    with pytest.raises(ValueError, match="at least one duty"):
        GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, duties=[]))
    GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, duties=["Write guides"]))
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "Harbor", ["Write guides"])


def test_changes_guardian_record_without_profile(tmp_path: Path) -> None:
    guardian = Guardian("river", "River", ["Review"])
    profile = GuardianStore(tmp_path).create_guardian(guardian, "Character")
    profile.unlink()

    GuardianStore(tmp_path).edit_guardian("river", lambda current: replace(current, name="Harbor", duties=["Write"]))

    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "Harbor", ["Write"])
    assert not profile.exists()


def test_edit_guardian_reloads_a_changed_record(tmp_path: Path) -> None:
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Review"]), "Character")

    def rename(current: Guardian) -> Guardian:
        if current.duties == ["Review"]:
            GuardianStore(tmp_path).edit_guardian("river", lambda fresh: replace(fresh, duties=["Review", "Write"]))
        return replace(current, name="Harbor")

    assert GuardianStore(tmp_path).edit_guardian("river", rename) == Guardian("river", "Harbor", ["Review", "Write"])
    assert GuardianStore(tmp_path).read_guardian("river") == Guardian("river", "Harbor", ["Review", "Write"])


@pytest.mark.parametrize("field", ["profile.md", "notes.md"])
def test_save_guardian_text_keeps_a_newer_edit(tmp_path: Path, field: GuardianTextField) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Developer"]), "Character")
    old = GuardianStore(tmp_path).read_guardian_text("river", field)
    assert old.text == ("Character" if field == "profile.md" else "")
    profile.with_name(field).write_bytes(b"Newer\r\n")
    with pytest.raises(FileChangedError, match="changed meanwhile"):
        GuardianStore(tmp_path).save_guardian_text("river", field, "My edit", tag=old.tag)
    assert profile.with_name(field).read_bytes() == b"Newer\r\n"
    current = GuardianStore(tmp_path).read_guardian_text("river", field)
    GuardianStore(tmp_path).save_guardian_text("river", field, "My edit\n", tag=current.tag)
    assert GuardianStore(tmp_path).read_guardian_text("river", field).text == "My edit\n"


def test_delete_guardian_can_finish_after_a_settings_failure(tmp_path: Path) -> None:
    guardian = Guardian("river", "River", ["Developer"])
    profile = GuardianStore(tmp_path).create_guardian(guardian, "Character")
    GuardianStore(tmp_path).create_guardian(Guardian("stone", "Stone", ["Review"]), "Character")
    own = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    peer = SessionStore(tmp_path).create_session("stone", "codex", "codex-a", tmp_path)
    SessionStore(tmp_path).save_thread(own.id, "conversation-a")
    handoff = SessionStore(tmp_path).sessions_folder() / own.id / "handoff.md"
    handoff.write_text("## Now\nWork to resume.", encoding="utf-8")
    settings = settings_path(tmp_path)
    settings.parent.mkdir()
    settings.write_text(
        '{"schemaVersion":1,"agents":[],"channels":[{"id":"river-bot","kind":"telegram","target":"123","guardian":"river"},{"id":"stone-bot","kind":"telegram","target":"456","guardian":"stone"}]}',
        encoding="utf-8",
    )
    assert GuardianStore(tmp_path).guardian_channel_links("river") == ["river-bot"]
    valid = settings.read_bytes()
    settings.write_text("bad settings", encoding="utf-8")
    with pytest.raises(_settings_io.SettingsError):
        GuardianStore(tmp_path).delete_guardian("river", SessionStore(tmp_path), remove_channel=partial(remove_channel, tmp_path, guardian="river", session_store=SessionStore(tmp_path)))
    assert GuardianStore(tmp_path).list_guardians().guardians["river"] == guardian
    with pytest.raises(ValueError, match="already exists"):
        GuardianStore(tmp_path).create_guardian(guardian, "Replacement")
    settings.write_bytes(valid)
    if sys.platform == "win32":
        handoff.chmod(stat.S_IREAD)
    assert (
        GuardianStore(tmp_path).delete_guardian("river", SessionStore(tmp_path), remove_channel=partial(remove_channel, tmp_path, guardian="river", session_store=SessionStore(tmp_path)))
        == "deleted: Guardian river"
    )
    assert (
        GuardianStore(tmp_path).delete_guardian("river", SessionStore(tmp_path), remove_channel=partial(remove_channel, tmp_path, guardian="river", session_store=SessionStore(tmp_path)))
        == "skip: Guardian river (already done)"
    )
    assert list(profile.parent.iterdir()) == []
    assert GuardianStore(tmp_path).list_guardians().problems == {}
    assert GuardianStore(tmp_path).new_guardian_id("River") == "river-2"
    assert list((SessionStore(tmp_path).sessions_folder() / own.id).iterdir()) == []
    with pytest.raises(ValueError, match="missing or unreadable"):
        SessionStore(tmp_path).read_session(own.id)
    assert SessionStore(tmp_path).read_session(peer.id).guardian == "stone"
    assert [link.id for link in _settings_io.load(tmp_path).channels] == ["stone-bot"]
    SessionStore(tmp_path).save_thread(own.id, "late-conversation")
    with pytest.raises(FileChangedError):
        SessionStore(tmp_path).save_handoff(own.id, "## Now\nMore work.", tags=SessionStore(tmp_path).read_handoff(own.id).tags)
    assert list((SessionStore(tmp_path).sessions_folder() / own.id).iterdir()) == []


def test_delete_guardian_leaves_an_unreadable_peer_session_alone(tmp_path: Path) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Developer"]), "Character")
    GuardianStore(tmp_path).create_guardian(Guardian("stone", "Stone", ["Review"]), "Character")
    own = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    peer = SessionStore(tmp_path).create_session("stone", "codex", "codex-a", tmp_path)
    broken = SessionStore(tmp_path).sessions_folder() / peer.id / "session.json"
    broken.write_bytes(b"bad record")

    assert (
        GuardianStore(tmp_path).delete_guardian("river", SessionStore(tmp_path), remove_channel=partial(remove_channel, tmp_path, guardian="river", session_store=SessionStore(tmp_path)))
        == "deleted: Guardian river"
    )
    assert list(profile.parent.iterdir()) == []
    assert list((SessionStore(tmp_path).sessions_folder() / own.id).iterdir()) == []
    assert broken.read_bytes() == b"bad record"


def test_delete_guardian_clears_files_written_after_deletion(tmp_path: Path) -> None:
    profile = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Developer"]), "Character")
    GuardianStore(tmp_path).delete_guardian("river", SessionStore(tmp_path), remove_channel=partial(remove_channel, tmp_path, guardian="river", session_store=SessionStore(tmp_path)))
    profile.parent.mkdir(exist_ok=True)
    profile.with_name("notes.md").write_bytes(b"late notes")

    assert (
        GuardianStore(tmp_path).delete_guardian("river", SessionStore(tmp_path), remove_channel=partial(remove_channel, tmp_path, guardian="river", session_store=SessionStore(tmp_path)))
        == "deleted: Guardian river"
    )
    assert list(profile.parent.iterdir()) == []
    assert GuardianStore(tmp_path).list_guardians().problems == {}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows file sharing prevents deletion")
def test_delete_guardian_names_the_open_file_and_keeps_the_profile(tmp_path: Path) -> None:
    guardian = Guardian("river", "River", ["Developer"])
    profile = GuardianStore(tmp_path).create_guardian(guardian, "Character")
    with profile.with_name("notes.md").open("rb"):
        with pytest.raises(ValueError, match=r"^Close notes\.md and try deleting again\.$"):
            GuardianStore(tmp_path).delete_guardian("river", SessionStore(tmp_path), remove_channel=partial(remove_channel, tmp_path, guardian="river", session_store=SessionStore(tmp_path)))
        assert "river" in GuardianStore(tmp_path).list_guardians().guardians
    assert (
        GuardianStore(tmp_path).delete_guardian("river", SessionStore(tmp_path), remove_channel=partial(remove_channel, tmp_path, guardian="river", session_store=SessionStore(tmp_path)))
        == "deleted: Guardian river"
    )
    assert list(profile.parent.iterdir()) == []


@pytest.mark.parametrize("field", ["profile.md", "notes.md"])
def test_save_guardian_text_preserves_bom_and_crlf(tmp_path: Path, field: GuardianTextField) -> None:
    path = GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Developer"]), "Character").with_name(field)
    original = b"\xef\xbb\xbfone\r\ntwo\r\n"
    path.write_bytes(original)
    current = GuardianStore(tmp_path).read_guardian_text("river", field)
    assert current.text == "one\ntwo\n"

    GuardianStore(tmp_path).save_guardian_text("river", field, current.text, tag=current.tag)
    assert path.read_bytes() == original
    GuardianStore(tmp_path).save_guardian_text("river", field, "one\nthree\n", tag=current.tag)
    assert path.read_bytes() == b"\xef\xbb\xbfone\r\nthree\r\n"
