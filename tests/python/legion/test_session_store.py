import os
import stat
import sys
from dataclasses import replace
from os import utime
from pathlib import Path
from typing import IO, Any
from uuid import UUID

import pytest
from app_fakes import make_link
from legion.core._files import FileChangedError
from legion.services.sessions import _session_store
from legion.services.sessions._conversation import Conversation
from legion.services.sessions._session import Session
from legion.services.sessions._session_row import session_rows
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores


def test_deleted_id_stays_reserved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(_session_store, "uuid4", lambda: UUID(int=0x1234))
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    handoff = SessionStore(tmp_path).sessions_folder() / source.id / "handoff.md"
    handoff.write_text("Work to resume.", encoding="utf-8")
    if sys.platform == "win32":
        handoff.chmod(stat.S_IREAD)
    SessionStore(tmp_path).delete(source.id)
    SessionStore(tmp_path).delete(source.id)
    next_session = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    assert next_session.id == "1235"
    assert list((SessionStore(tmp_path).sessions_folder() / source.id).iterdir()) == []
    assert [row.id for row in session_rows(pytest.fail, stores=Stores(tmp_path))] == [next_session.id]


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
            SessionStore(tmp_path).delete(source.id)
        assert SessionStore(tmp_path).read(source.id).id == source.id
    SessionStore(tmp_path).delete(source.id)
    SessionStore(tmp_path).delete(source.id)
    assert list(folder.iterdir()) == []


def test_pin_and_unpin_keep_last_activity(tmp_path: Path) -> None:
    source = SessionStore(tmp_path).create_session("river", "codex", "codex-a", tmp_path)
    path = SessionStore(tmp_path).sessions_folder() / source.id / "conversations" / f"{source.conversations[0].id}.json"
    utime(path, (1_700_000_000, 1_700_000_000))
    before = path.stat().st_mtime_ns
    for pinned in (True, False):
        SessionStore(tmp_path).pin_session(source.id, pinned)
        assert SessionStore(tmp_path).read(source.id).pinned == pinned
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
    final = SessionStore(tmp_path).read(source.id)
    assert final.pinned
    assert final.title == "Owner's title"
    with pytest.raises(ValueError, match="The owner set this title"):
        SessionStore(tmp_path).rename_session(source.id, "Guardian's title", by_owner=False)


@pytest.mark.parametrize("record", ["title", "handoff"])
def test_a_write_in_progress_cannot_restore_a_removed_session(tmp_path: Path, record: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SessionStore(tmp_path)
    source = store.create_session("river", "codex", "codex-a", tmp_path)

    def change_title(session: Session) -> Session:
        store.delete(session.id)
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
                store.delete(source.id)
            return open_file(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", delete_during_read)
        with pytest.raises(FileChangedError):
            store.save_handoff(source.id, "## Now\nToo late.\n", tags=tags)
    assert list((SessionStore(tmp_path).sessions_folder() / source.id).iterdir()) == []


@pytest.mark.parametrize("change", ["edit", "discard"])
def test_a_folder_linked_while_a_record_is_read_is_not_changed(tmp_path: Path, change: str, monkeypatch: pytest.MonkeyPatch) -> None:
    store = SessionStore(tmp_path)
    source = store.create_session("river", "codex", "codex-a", tmp_path)
    conversation = source.conversations[0]
    folder = store.sessions_folder() / source.id
    moved = tmp_path / "moved"
    name = "session.json" if change == "edit" else f"conversations/{conversation.id}.json"
    owner, method = (Path, "read_bytes") if change == "edit" else (Conversation, "read")
    read = getattr(owner, method)

    def link_after_read(path: Path, *args: Any, **kwargs: Any) -> Any:
        data = read(path, *args, **kwargs)
        if path == folder / name and not moved.exists():
            folder.rename(moved)
            make_link(folder, moved)
        return data

    before = (folder / name).read_bytes()
    monkeypatch.setattr(owner, method, link_after_read if change == "edit" else staticmethod(link_after_read))
    actions = {"edit": lambda: store.pin_session(source.id, True), "discard": lambda: store.discard_unstarted_conversation(source.id, conversation)}
    with pytest.raises(ValueError, match="linked or unreadable"):
        actions[change]()
    assert (moved / name).read_bytes() == before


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


def test_session_keeps_activity_for_each_conversation(tmp_path: Path) -> None:
    store = SessionStore(tmp_path)
    session = store.create_session("river", "codex", "codex-a", tmp_path)
    first = session.conversations[0]
    second = store.create_conversation(session.id, "claude", "claude-a", tmp_path)
    for path in (store.sessions_folder() / session.id / "conversations").iterdir():
        os.utime(path, (1, 1))
    store.save_conversation_thread(session.id, first.id, "first-chat")

    updated = store.read(session.id)
    assert [item.account for item in updated.conversations] == ["codex-a", "claude-a"]
    assert updated.conversations[0].thread == "first-chat"
    assert updated.conversations[1].id == second.id
    assert updated.last_activity == updated.conversations[0].last_activity
