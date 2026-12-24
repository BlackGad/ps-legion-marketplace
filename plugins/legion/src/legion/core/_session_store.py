import json
import re
import stat
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from functools import partial
from os import fstat, rmdir, utime
from pathlib import Path
from uuid import uuid4

from legion.core._atomic_write import FileChangedError, atomic_write_bytes, retry_busy
from legion.core._home import (
    is_reparse_stat,
    owner_path_safe,
    resolve_directory,
    unlink_file,
    unlink_readonly,
)
from legion.core._session import Session, validate_title

SHORT_ID = re.compile(r"[0-9a-f]{4}")


@dataclass(frozen=True)
class SessionSnapshot:
    session: Session
    data: bytes


def sessions_folder(home: Path) -> Path:
    return home / ".legion" / "sessions"


def _record_path(home: Path, session_id: str, file: str) -> Path:
    if not SHORT_ID.fullmatch(session_id):
        raise ValueError("invalid session ID")
    path = sessions_folder(home) / session_id / file
    if not owner_path_safe(path, home):
        raise ValueError(f"session {session_id}: {file} is linked or unreadable")
    return path


def create_session(home: Path, guardian: str, tool: str, account: str, folder: Path, *, source: Session | None = None, handoff: bytes | None = None) -> Session:
    root = sessions_folder(home)
    if not owner_path_safe(root, home):
        raise ValueError("sessions folder is linked or unreadable")
    root.mkdir(parents=True, exist_ok=True)
    start = uuid4().int & 0xFFFF
    for offset in range(0x10000):
        session_id = f"{(start + offset) & 0xFFFF:04x}"
        try:
            (root / session_id).mkdir()
        except FileExistsError:
            continue
        now = datetime.now(UTC)
        session = Session(session_id, guardian, tool, account, resolve_directory(folder), now, now)
        if source is not None:
            session = replace(session, title=source.title, title_by_owner=source.title_by_owner, copy_root=source.copy_root or source.id)
        try:
            if handoff is not None:
                atomic_write_bytes(_record_path(home, session_id, "handoff.md"), handoff, keep_mode=False)
            _write_session(home, session, verify=None)
            return read_session(home, session_id)
        except (OSError, ValueError):
            delete_session(home, session_id)
            raise
    raise ValueError("no short session IDs available")


def save_session(home: Path, session: Session, *, previous: bytes, keep_activity: bool = False) -> None:
    path = _record_path(home, session.id, "session.json")

    def unchanged() -> bool:
        with suppress(FileNotFoundError):
            return path.read_bytes() == previous
        return False

    _write_session(home, session, verify=unchanged, keep_activity=keep_activity)


def _write_session(home: Path, session: Session, *, verify: Callable[[], bool] | None, keep_activity: bool = False) -> None:
    path = _record_path(home, session.id, "session.json")
    if not path.parent.is_dir():
        raise ValueError(f"session {session.id} is missing")
    data = asdict(session) | {"folder": str(session.folder), "created": session.created.isoformat()}
    del data["last_activity"]
    if not session.pinned:
        del data["pinned"]
    if session.copy_root is None:
        del data["copy_root"]
    atomic_write_bytes(path, (json.dumps(data, indent=2) + "\n").encode(), keep_mode=False, verify=verify, keep_mtime=keep_activity)


def edit_session(home: Path, session_id: str, edit: Callable[[Session], Session], *, keep_activity: bool = False) -> Session | None:
    while True:
        snapshot = read_session_snapshot(home, session_id)
        updated = edit(snapshot.session)
        if updated == snapshot.session:
            return None
        try:
            retry_busy(partial(save_session, home, updated, previous=snapshot.data, keep_activity=keep_activity), lambda error: error)
        except FileChangedError:
            continue
        return updated


def pin_session(home: Path, session_id: str, pinned: bool) -> None:
    edit_session(home, session_id, lambda session: replace(session, pinned=pinned), keep_activity=True)


def session_removed(home: Path, session_id: str) -> bool:
    with suppress(ValueError):
        record = _record_path(home, session_id, "session.json")
        return record.parent.is_dir() and not record.exists()
    return False


def _delete_entry(path: Path, readonly_root: Path | None) -> None:
    def remove() -> None:
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            if not is_reparse_stat(info):
                for child in path.iterdir():
                    _delete_entry(child, readonly_root)
            try:
                path.rmdir()
            except PermissionError as error:
                if readonly_root is None:
                    raise
                unlink_readonly(readonly_root, rmdir, str(path), error)
        else:
            unlink_file(path, readonly_root=readonly_root)

    with suppress(FileNotFoundError):
        retry_busy(remove, lambda error: OSError(f"Close {path.name} and try deleting again.") if isinstance(error, PermissionError) else error)


def delete_session(home: Path, session_id: str, *, clear_readonly: bool = False) -> None:
    record = _record_path(home, session_id, "session.json")
    try:
        entries = list(record.parent.iterdir())
    except FileNotFoundError:
        return
    readonly_root = record.parent if clear_readonly else None
    for entry in entries:
        if entry != record:
            _delete_entry(entry, readonly_root)
    _delete_entry(record, readonly_root)


def remove_unstarted_session(home: Path, session_id: str) -> None:
    record = _record_path(home, session_id, "session.json")
    try:
        record.unlink()
    except FileNotFoundError:
        return
    _record_path(home, session_id, "thread.json").unlink(missing_ok=True)
    record.parent.rmdir()


def touch_session(home: Path, session_id: str) -> None:
    if session_id:
        with suppress(OSError, ValueError):
            utime(_record_path(home, session_id, "session.json"), None)


def read_session(home: Path, session_id: str) -> Session:
    return read_session_snapshot(home, session_id).session


def read_session_snapshot(home: Path, session_id: str) -> SessionSnapshot:
    try:
        path = _record_path(home, session_id, "session.json")
        with retry_busy(lambda: path.open("rb"), lambda error: error) as record:
            used_at = datetime.fromtimestamp(fstat(record.fileno()).st_mtime, UTC)
            raw = record.read()
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("id") != session_id:
            raise ValueError
        guardian, tool, account, folder, created = [data[key] for key in ("guardian", "tool", "account", "folder", "created")]
        if not all(isinstance(value, str) and value for value in (guardian, tool, account, folder, created)) or not Path(folder).is_absolute():
            raise ValueError
        created_at = datetime.fromisoformat(created)
        if created_at.tzinfo is None:
            raise ValueError
        title = data.get("title")
        title_by_owner = data.get("title_by_owner", False)
        if title is not None:
            if not isinstance(title, str):
                raise ValueError
            validate_title(title)
        pinned = data.get("pinned", False)
        if not isinstance(pinned, bool) or not isinstance(title_by_owner, bool) or (title_by_owner and title is None):
            raise ValueError
        copy_root = data.get("copy_root")
        if copy_root is not None and (not isinstance(copy_root, str) or not SHORT_ID.fullmatch(copy_root)):
            raise ValueError
        session = Session(session_id, guardian, tool, account, Path(folder), created_at, used_at, title, title_by_owner, pinned, copy_root)
        return SessionSnapshot(session, raw)
    except (ValueError, OSError, OverflowError, KeyError, RecursionError):
        raise ValueError(f"session {session_id} is missing or unreadable") from None


def list_sessions(home: Path, warn: Callable[[str], None]) -> list[Session]:
    root = sessions_folder(home)
    sessions = []
    try:
        if not owner_path_safe(root, home):
            raise OSError
        for path in root.iterdir():
            if not SHORT_ID.fullmatch(path.name):
                continue
            record = path / "session.json"
            try:
                if not owner_path_safe(path, home):
                    raise OSError
                record.lstat()
                sessions.append(read_session(home, path.name))
            except (FileNotFoundError, NotADirectoryError):
                continue
            except (OSError, ValueError):
                warn(f"session {path.name} record is unreadable; check or restore {record}")
    except FileNotFoundError:
        pass
    except OSError:
        warn(f"sessions folder is unreadable; check access to {root}")
    return sorted(sessions, key=lambda session: (session.last_activity, session.id), reverse=True)


def read_thread(home: Path, session_id: str) -> str:
    try:
        thread = json.loads(_record_path(home, session_id, "thread.json").read_bytes())
        if isinstance(thread, str) and thread:
            return thread
    except FileNotFoundError:
        return ""
    except (ValueError, OSError, RecursionError):
        pass
    raise ValueError(f"session {session_id} conversation record is unreadable")


def save_thread(home: Path, session_id: str, thread: str) -> None:
    path = _record_path(home, session_id, "thread.json")
    record = _record_path(home, session_id, "session.json")
    if record.is_file():
        with suppress(FileChangedError):
            retry_busy(lambda: atomic_write_bytes(path, (json.dumps(thread) + "\n").encode(), keep_mode=False, verify=record.is_file), lambda error: error)
