from dataclasses import replace
from pathlib import Path
from uuid import UUID

import pytest
from legion.core import _session_store
from legion.core._atomic_write import FileChangedError
from legion.core._session import Session
from legion.core._session_copy import copy_session
from legion.core._session_handoff import read_handoff, save_handoff
from legion.core._session_rename import rename_session
from legion.core._session_row import recent_sessions, session_rows
from legion.core._session_store import (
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
    delete_session(tmp_path, source.id)
    delete_session(tmp_path, source.id)
    next_session = create_session(tmp_path, "river", "codex", "codex-a", tmp_path)
    assert next_session.id == "1235"
    assert list((sessions_folder(tmp_path) / source.id).iterdir()) == []
    assert [row.id for row in session_rows(tmp_path, pytest.fail)] == [next_session.id]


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
    assert copy.copied_from == source.id
    assert latest.copied_from == copy.id
    assert latest.title == before.title
    assert latest.title_by_owner
    assert not copy.pinned
    touch_session(tmp_path, copy.id)
    assert [row.id for row in recent_sessions(session_rows(tmp_path, pytest.fail))] == [source.id, latest.id]
    delete_session(tmp_path, copy.id)
    pin_session(tmp_path, source.id, False)
    rows = session_rows(tmp_path, pytest.fail)
    assert len(rows) == 2
    assert [row.id for row in recent_sessions(rows)] == [latest.id]
