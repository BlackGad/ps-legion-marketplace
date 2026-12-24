import stat
import sys
from dataclasses import replace
from os import utime
from pathlib import Path
from typing import IO, Any
from uuid import UUID

import pytest
from legion.core._atomic_write import FileChangedError
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions import _session_store
from legion.services.sessions._session import Session
from legion.services.sessions._session_row import recent_sessions, session_rows
from legion.services.sessions._session_store import SessionStore


def test_deleted_id_stays_reserved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(_session_store, "uuid4", lambda: UUID(int=0x1234))
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    handoff = SessionStore(tmp_path).sessions_folder() / source.id / "handoff.md"
    handoff.write_text("Work to resume.", encoding="utf-8")
    if sys.platform == "win32":
        handoff.chmod(stat.S_IREAD)
    SessionStore(tmp_path).delete_session(source.id)
    SessionStore(tmp_path).delete_session(source.id)
    next_session = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    assert next_session.id == "1235"
    assert list((SessionStore(tmp_path).sessions_folder() / source.id).iterdir()) == []
    assert [row.id for row in session_rows(pytest.fail, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))] == [next_session.id]


def test_delete_retries_after_a_file_is_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    folder = SessionStore(tmp_path).sessions_folder() / source.id
    handoff = folder / "handoff.md"
    SessionStore(tmp_path).save_handoff(source.id, "## Now\nSome work.\n", tags=SessionStore(tmp_path).read_handoff(source.id).tags)
    (folder / "extra").mkdir()
    (folder / "extra" / "notes.md").touch()
    unlink = Path.unlink

    def held_open(path: Path, missing_ok: bool = False) -> None:
        if path == handoff:
            raise PermissionError("file is open")
        unlink(path, missing_ok=missing_ok)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", held_open)
        with pytest.raises(OSError, match=r"^Close handoff\.md and try deleting again\.$"):
            SessionStore(tmp_path).delete_session(source.id)
        assert SessionStore(tmp_path).read_session(source.id).id == source.id
    SessionStore(tmp_path).delete_session(source.id)
    SessionStore(tmp_path).delete_session(source.id)
    assert list(folder.iterdir()) == []


def test_copy_keeps_damaged_handoff_text(tmp_path: Path) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    text = b"Edited by hand.\r\nReview the next change.\r\n"
    folder = SessionStore(tmp_path).sessions_folder()
    (folder / source.id / "handoff.md").write_bytes(text)
    copy = SessionStore(tmp_path).copy_session(source.id, "claude", "claude-a")
    assert (folder / copy.id / "handoff.md").read_bytes() == text
    assert (folder / source.id / "handoff.md").read_bytes() == text


def test_failed_copy_write_leaves_the_original_and_reserves_the_copy_id(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    handoff = "## Now\nSome work.\n"
    SessionStore(tmp_path).save_handoff(source.id, handoff, tags=SessionStore(tmp_path).read_handoff(source.id).tags)
    replace_file = Path.replace

    def fail_record_write(path: Path, target: Path) -> Path:
        if target.name == "session.json":
            raise OSError("record write failed")
        return replace_file(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_record_write)
        with pytest.raises(OSError, match="record write failed"):
            SessionStore(tmp_path).copy_session(source.id, "claude", "claude-a")
    assert [row.id for row in session_rows(pytest.fail, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))] == [source.id]
    assert SessionStore(tmp_path).read_handoff(source.id).text == handoff
    [reserved] = [path for path in SessionStore(tmp_path).sessions_folder().iterdir() if path.name != source.id]
    assert list(reserved.iterdir()) == []


def test_pin_and_unpin_keep_last_activity(tmp_path: Path) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    path = SessionStore(tmp_path).sessions_folder() / source.id / "session.json"
    utime(path, (1_700_000_000, 1_700_000_000))
    before = path.stat().st_mtime_ns
    for pinned in (True, False):
        SessionStore(tmp_path).pin_session(source.id, pinned)
        assert SessionStore(tmp_path).read_session(source.id).pinned == pinned
        assert path.stat().st_mtime_ns == before


def test_edit_reloads_a_changed_record_and_keeps_the_owners_title(tmp_path: Path) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    titles = []

    def pin(record: Session) -> Session:
        titles.append(record.title)
        if record.title is None:
            SessionStore(tmp_path).rename_session(record.id, "Owner's title")
        return replace(record, pinned=True)

    SessionStore(tmp_path).edit_session(source.id, pin)
    assert titles == [None, "Owner's title"]
    final = SessionStore(tmp_path).read_session(source.id)
    assert final.pinned
    assert final.title == "Owner's title"
    with pytest.raises(ValueError, match="The owner set this title"):
        SessionStore(tmp_path).rename_session(source.id, "Guardian's title", by_owner=False)


@pytest.mark.parametrize("record", ["title", "handoff"])
def test_a_write_in_progress_cannot_restore_a_removed_session(tmp_path: Path, record: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SessionStore(tmp_path)
    source = store.create_session("river", "codex", "codex-a", tmp_path)

    def change_title(session: Session) -> Session:
        store.delete_session(session.id)
        return replace(session, title="Too late")

    if record == "title":
        with pytest.raises(ValueError, match="missing or unreadable"):
            store.edit_session(source.id, change_title)
    else:
        tags = store.read_handoff(source.id).tags
        tags = store.save_handoff(source.id, "## Now\nFirst save.\n", tags=tags)
        handoff = store.read_handoff(source.id).path
        open_file = Path.open

        def delete_during_read(path: Path, *args: Any, **kwargs: Any) -> IO[Any]:
            if path == handoff:
                store.delete_session(source.id)
            return open_file(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", delete_during_read)
        with pytest.raises(FileChangedError):
            store.save_handoff(source.id, "## Now\nToo late.\n", tags=tags)
    assert list((SessionStore(tmp_path).sessions_folder() / source.id).iterdir()) == []


def test_handoff_store_requires_the_last_read_tag(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    session = store.create_session("river", "codex", "codex-a", tmp_path)
    original_tags = store.read_handoff(session.id).tags
    first = "## Now\nFirst save."
    tags = store.save_handoff(session.id, first, tags=original_tags)
    assert tags == store.read_handoff(session.id).tags
    with pytest.raises(FileChangedError):
        store.save_handoff(session.id, "## Now\nStale edit.", tags=original_tags)
    assert store.read_handoff(session.id).text == first


def test_copies_keep_their_line_after_a_source_is_deleted(tmp_path: Path) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    SessionStore(tmp_path).rename_session(source.id, "Review changes")
    SessionStore(tmp_path).pin_session(source.id, True)
    handoff = "## Now\nReview the next change.\n"
    SessionStore(tmp_path).save_handoff(source.id, handoff, tags=SessionStore(tmp_path).read_handoff(source.id).tags)
    SessionStore(tmp_path).save_thread(source.id, "example-conversation")
    before = SessionStore(tmp_path).read_session(source.id)
    copy = SessionStore(tmp_path).copy_session(source.id, "claude", "claude-a")
    latest = SessionStore(tmp_path).copy_session(copy.id, "codex", "codex-a")
    assert SessionStore(tmp_path).read_session(source.id) == before
    assert SessionStore(tmp_path).read_thread(source.id) == "example-conversation"
    assert SessionStore(tmp_path).read_thread(copy.id) == ""
    assert SessionStore(tmp_path).read_handoff(copy.id).text == SessionStore(tmp_path).read_handoff(latest.id).text == handoff
    assert copy.copy_root == latest.copy_root == source.id
    assert latest.title == before.title
    assert latest.title_by_owner
    assert not copy.pinned
    utime(SessionStore(tmp_path).sessions_folder() / latest.id / "session.json", (1_700_000_000, 1_700_000_000))
    SessionStore(tmp_path).touch_session(copy.id)
    assert [row.id for row in recent_sessions(session_rows(pytest.fail, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path)))] == [source.id, copy.id]
    SessionStore(tmp_path).delete_session(copy.id)
    SessionStore(tmp_path).pin_session(source.id, False)
    rows = session_rows(pytest.fail, guardian_store=GuardianStore(tmp_path), session_store=SessionStore(tmp_path))
    assert len(rows) == 2
    assert [row.id for row in recent_sessions(rows)] == [source.id]
