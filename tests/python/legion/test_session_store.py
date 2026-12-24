import stat
import sys
from dataclasses import replace
from os import utime
from pathlib import Path
from uuid import UUID

import pytest
from legion.core._atomic_write import FileChangedError
from legion.services.sessions import _session_store
from legion.services.sessions._session import Session
from legion.services.sessions._session_copy import copy_session
from legion.services.sessions._session_handoff import read_handoff, save_handoff
from legion.services.sessions._session_rename import rename_session
from legion.services.sessions._session_row import recent_sessions, session_rows
from legion.services.sessions._session_store import (
    create_session,
    delete_session,
    edit_session,
    pin_session,
    read_session,
    read_thread,
    save_thread,
    sessions_folder,
    touch_session,
)


def test_deleted_id_stays_reserved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(_session_store, "uuid4", lambda: UUID(int=0x1234))
    source = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    handoff = sessions_folder(tmp_path) / source.id / "handoff.md"
    handoff.write_text("Work to resume.", encoding="utf-8")
    if sys.platform == "win32":
        handoff.chmod(stat.S_IREAD)
    delete_session(tmp_path, source.id)
    delete_session(tmp_path, source.id)
    next_session = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    assert next_session.id == "1235"
    assert list((sessions_folder(tmp_path) / source.id).iterdir()) == []
    assert [row.id for row in session_rows(tmp_path, pytest.fail)] == [next_session.id]


def test_delete_retries_after_a_file_is_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    folder = sessions_folder(tmp_path) / source.id
    handoff = folder / "handoff.md"
    save_handoff(tmp_path, source.id, "## Now\nSome work.\n")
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
            delete_session(tmp_path, source.id)
        assert read_session(tmp_path, source.id).id == source.id
    delete_session(tmp_path, source.id)
    delete_session(tmp_path, source.id)
    assert list(folder.iterdir()) == []


def test_copy_keeps_damaged_handoff_text(tmp_path: Path) -> None:
    source = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    text = b"Edited by hand.\r\nReview the next change.\r\n"
    folder = sessions_folder(tmp_path)
    (folder / source.id / "handoff.md").write_bytes(text)
    copy = copy_session(tmp_path, source.id, "claude", "claude-a")
    assert (folder / copy.id / "handoff.md").read_bytes() == text
    assert (folder / source.id / "handoff.md").read_bytes() == text


def test_failed_copy_write_leaves_the_original_and_reserves_the_copy_id(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    source = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    handoff = "## Now\nSome work.\n"
    save_handoff(tmp_path, source.id, handoff)
    replace_file = Path.replace

    def fail_record_write(path: Path, target: Path) -> Path:
        if target.name == "session.json":
            raise OSError("record write failed")
        return replace_file(path, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "replace", fail_record_write)
        with pytest.raises(OSError, match="record write failed"):
            copy_session(tmp_path, source.id, "claude", "claude-a")
    assert [row.id for row in session_rows(tmp_path, pytest.fail)] == [source.id]
    assert read_handoff(tmp_path, source.id).text == handoff
    [reserved] = [path for path in sessions_folder(tmp_path).iterdir() if path.name != source.id]
    assert list(reserved.iterdir()) == []


def test_pin_and_unpin_keep_last_activity(tmp_path: Path) -> None:
    source = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    path = sessions_folder(tmp_path) / source.id / "session.json"
    utime(path, (1_700_000_000, 1_700_000_000))
    before = path.stat().st_mtime_ns
    for pinned in (True, False):
        pin_session(tmp_path, source.id, pinned)
        assert read_session(tmp_path, source.id).pinned == pinned
        assert path.stat().st_mtime_ns == before


def test_edit_reloads_a_changed_record_and_keeps_the_owners_title(tmp_path: Path) -> None:
    source = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    titles = []

    def pin(record: Session) -> Session:
        titles.append(record.title)
        if record.title is None:
            rename_session(tmp_path, record.id, "Owner's title")
        return replace(record, pinned=True)

    edit_session(tmp_path, source.id, pin)
    assert titles == [None, "Owner's title"]
    final = read_session(tmp_path, source.id)
    assert final.pinned
    assert final.title == "Owner's title"
    with pytest.raises(ValueError, match="The owner set this title"):
        rename_session(tmp_path, source.id, "Guardian's title", by_owner=False)


@pytest.mark.parametrize("record", ["title", "handoff"])
def test_a_write_in_progress_cannot_restore_a_removed_session(tmp_path: Path, record: str) -> None:
    source = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)

    def change_title(session: Session) -> Session:
        delete_session(tmp_path, session.id)
        return replace(session, title="Too late")

    def check_handoff() -> bool:
        delete_session(tmp_path, source.id)
        return True

    if record == "title":
        with pytest.raises(ValueError, match="missing or unreadable"):
            edit_session(tmp_path, source.id, change_title)
    else:
        with pytest.raises(FileChangedError):
            save_handoff(tmp_path, source.id, "## Now\nToo late.\n", verify=check_handoff)
    assert list((sessions_folder(tmp_path) / source.id).iterdir()) == []


def test_copies_keep_their_line_after_a_source_is_deleted(tmp_path: Path) -> None:
    source = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    rename_session(tmp_path, source.id, "Review changes")
    pin_session(tmp_path, source.id, True)
    handoff = "## Now\nReview the next change.\n"
    save_handoff(tmp_path, source.id, handoff)
    save_thread(tmp_path, source.id, "example-conversation")
    before = read_session(tmp_path, source.id)
    copy = copy_session(tmp_path, source.id, "claude", "claude-a")
    latest = copy_session(tmp_path, copy.id, "codex", "codex-a")
    assert read_session(tmp_path, source.id) == before
    assert read_thread(tmp_path, source.id) == "example-conversation"
    assert read_thread(tmp_path, copy.id) == ""
    assert read_handoff(tmp_path, copy.id).text == read_handoff(tmp_path, latest.id).text == handoff
    assert copy.copy_root == latest.copy_root == source.id
    assert latest.title == before.title
    assert latest.title_by_owner
    assert not copy.pinned
    utime(sessions_folder(tmp_path) / latest.id / "session.json", (1_700_000_000, 1_700_000_000))
    touch_session(tmp_path, copy.id)
    assert [row.id for row in recent_sessions(session_rows(tmp_path, pytest.fail))] == [source.id, copy.id]
    delete_session(tmp_path, copy.id)
    pin_session(tmp_path, source.id, False)
    rows = session_rows(tmp_path, pytest.fail)
    assert len(rows) == 2
    assert [row.id for row in recent_sessions(rows)] == [source.id]
