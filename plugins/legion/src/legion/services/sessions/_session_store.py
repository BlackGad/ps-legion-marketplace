from __future__ import annotations

import json
import re
import stat
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from functools import partial
from os import fstat, utime
from os.path import lexists
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from legion.core._atomic_write import FileChangedError, atomic_write_bytes, retry_busy
from legion.core._home import owner_path_safe, resolve_directory
from legion.core._launch_record import SHORT_ID

if TYPE_CHECKING:
    from legion.services.sessions._session import Session
    from legion.services.sessions._session_handoff import SessionHandoff

_HANDOFF_MAX_BYTES = 1024 * 1024


@dataclass(frozen=True)
class SessionSnapshot:
    session: Session
    data: bytes


def _check_size(data: bytes) -> None:
    if len(data) > _HANDOFF_MAX_BYTES:
        raise ValueError("Shorten the whole handoff to at most 1 MiB (1,048,576 UTF-8 bytes). Remove completed detail or move it to the repository's history.")


def _handoff_now(text: str) -> str:
    from legion.core._text import markdown_headings, outside_fences

    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "## Now":
        raise ValueError("Begin the handoff with `## Now` on the first line.")
    # An open fence hides the extra blank line as well as all later headings.
    visible = outside_fences([line.rstrip("\r\n") for line in lines] + [""])
    headings = markdown_headings(visible)
    end = next((index for index, (level, _) in headings.items() if index > 0 and level <= 2), len(lines))
    if end == len(lines) and len(lines) not in visible:
        raise ValueError("Close the code fence in the `## Now` section before saving.")
    if len("".join(lines[:end]).encode("utf-8")) > 1024:
        raise ValueError("Shorten the `## Now` section to at most 1 KiB (1,024 UTF-8 bytes).")
    now = "".join(lines[1:end]).strip("\r\n")
    return now if now.strip() else ""


class HandoffTagRequiredError(ValueError):
    pass


class SessionStore:
    def __init__(self, home: Path) -> None:
        self.home = home

    def sessions_folder(self) -> Path:
        return self.home / ".legion" / "sessions"

    def open_reads_path(self, session_id: str) -> Path:
        return self.sessions_folder() / session_id / "open.reads.d"

    def _record_path(self, session_id: str, file: str) -> Path:
        if not SHORT_ID.fullmatch(session_id):
            raise ValueError("invalid session ID")
        path = self.sessions_folder() / session_id / file
        if not owner_path_safe(path, self.home):
            raise ValueError(f"session {session_id}: {file} is linked or unreadable")
        return path

    def create_session(self, guardian: str, tool: str, account: str, folder: Path, *, source: Session | None = None, handoff: bytes | None = None, open_chat: bool = False) -> Session:
        from datetime import UTC, datetime

        from legion.services.sessions._session import Session

        root = self.sessions_folder()
        if not owner_path_safe(root, self.home):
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
            session = Session(session_id, guardian, tool, account, resolve_directory(folder), now, now, open_launch_id=uuid4().hex if open_chat else "")
            if source is not None:
                session = replace(session, title=source.title, title_by_owner=source.title_by_owner, copy_root=source.copy_root or source.id)
            try:
                if handoff is not None:
                    from legion.services.sessions._session_handoff import HANDOFF_FILE

                    atomic_write_bytes(self._record_path(session_id, HANDOFF_FILE), handoff, keep_mode=False)
                self._write_session(session, verify=None)
                return self.read_session(session_id)
            except (OSError, ValueError):
                self.delete_session(session_id)
                raise
        raise ValueError("no short session IDs available")

    def _save_session(self, session: Session, *, previous: bytes, keep_activity: bool = False) -> None:
        path = self._record_path(session.id, "session.json")

        def unchanged() -> bool:
            with suppress(FileNotFoundError):
                return path.read_bytes() == previous
            return False

        self._write_session(session, verify=unchanged, keep_activity=keep_activity)

    def _write_session(self, session: Session, *, verify: Callable[[], bool] | None, keep_activity: bool = False) -> None:
        path = self._record_path(session.id, "session.json")
        if not path.parent.is_dir():
            raise ValueError(f"session {session.id} is missing")
        data = asdict(session) | {"folder": str(session.folder), "created": session.created.isoformat()}
        del data["last_activity"]
        if not session.pinned:
            del data["pinned"]
        if session.copy_root is None:
            del data["copy_root"]
        if not session.open_launch_id:
            del data["open_launch_id"]
        atomic_write_bytes(path, (json.dumps(data, indent=2) + "\n").encode(), keep_mode=False, verify=verify, keep_mtime=keep_activity)

    def edit_session(self, session_id: str, edit: Callable[[Session], Session], *, keep_activity: bool = False) -> Session | None:
        while True:
            snapshot = self._read_session_snapshot(session_id)
            updated = edit(snapshot.session)
            if updated == snapshot.session:
                return None
            try:
                retry_busy(partial(self._save_session, updated, previous=snapshot.data, keep_activity=keep_activity))
            except FileChangedError:
                continue
            return updated

    def pin_session(self, session_id: str, pinned: bool) -> None:
        self.edit_session(session_id, lambda session: replace(session, pinned=pinned), keep_activity=True)

    def session_removed(self, session_id: str) -> bool:
        with suppress(ValueError):
            record = self._record_path(session_id, "session.json")
            return record.parent.is_dir() and not record.exists()
        return False

    def delete_session(self, session_id: str) -> None:
        from legion.core._clear_folder import clear_folder

        record = self._record_path(session_id, "session.json")
        clear_folder(record.parent, last=record.name)

    def remove_unstarted_session(self, session_id: str) -> None:
        record = self._record_path(session_id, "session.json")
        try:
            record.unlink()
        except FileNotFoundError:
            return
        self._record_path(session_id, "thread.json").unlink(missing_ok=True)
        record.parent.rmdir()

    def touch_session(self, session_id: str) -> None:
        if session_id:
            with suppress(OSError, ValueError):
                utime(self._record_path(session_id, "session.json"), None)

    def read_session(self, session_id: str) -> Session:
        return self._read_session_snapshot(session_id).session

    def _read_session_snapshot(self, session_id: str) -> SessionSnapshot:
        from datetime import UTC, datetime

        from legion.services.sessions._session import Session, validate_title

        try:
            path = self._record_path(session_id, "session.json")
            with retry_busy(lambda: path.open("rb")) as record:
                used_at = datetime.fromtimestamp(fstat(record.fileno()).st_mtime, UTC)
                raw = record.read()
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("id") != session_id:
                raise ValueError
            guardian, tool, account, folder, created = [data[key] for key in ("guardian", "tool", "account", "folder", "created")]
            open_launch_id = data.get("open_launch_id", "")
            if not isinstance(open_launch_id, str) or (open_launch_id and UUID(hex=open_launch_id).hex != open_launch_id):
                raise ValueError
            if not isinstance(account, str) or (not account and not open_launch_id):
                raise ValueError
            if not all(isinstance(value, str) and value for value in (guardian, tool, folder, created)) or not Path(folder).is_absolute():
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
            session = Session(session_id, guardian, tool, account, Path(folder), created_at, used_at, title, title_by_owner, pinned, copy_root, open_launch_id)
            return SessionSnapshot(session, raw)
        except (ValueError, OSError, OverflowError, KeyError, RecursionError):
            raise ValueError(f"session {session_id} is missing or unreadable") from None

    def list_sessions(self, warn: Callable[[str], None]) -> list[Session]:
        root = self.sessions_folder()
        sessions = []
        try:
            if not owner_path_safe(root, self.home):
                raise OSError
            for path in root.iterdir():
                if not SHORT_ID.fullmatch(path.name):
                    continue
                record = path / "session.json"
                try:
                    if not owner_path_safe(path, self.home):
                        raise OSError
                    record.lstat()
                    sessions.append(self.read_session(path.name))
                except (FileNotFoundError, NotADirectoryError):
                    continue
                except (OSError, ValueError):
                    warn(f"session {path.name} record is unreadable; check or restore {record}")
        except FileNotFoundError:
            pass
        except OSError:
            warn(f"sessions folder is unreadable; check access to {root}")
        return sorted(sessions, key=lambda session: (session.last_activity, session.id), reverse=True)

    def read_thread(self, session_id: str) -> str:
        try:
            thread = json.loads(self._record_path(session_id, "thread.json").read_bytes())
            if isinstance(thread, str) and thread:
                return thread
        except FileNotFoundError:
            return ""
        except (ValueError, OSError, RecursionError):
            pass
        raise ValueError(f"session {session_id} conversation record is unreadable")

    def save_thread(self, session_id: str, thread: str) -> None:
        path = self._record_path(session_id, "thread.json")
        record = self._record_path(session_id, "session.json")
        if record.is_file():
            with suppress(FileChangedError):
                retry_busy(lambda: atomic_write_bytes(path, (json.dumps(thread) + "\n").encode(), keep_mode=False, verify=record.is_file))

    def copy_session(self, session_id: str, tool: str, account: str, *, folder: Path | None = None, open_chat: bool = False) -> Session:
        from legion.services.sessions._session_handoff import HANDOFF_FILE

        try:
            handoff = self._read_handoff_bytes(session_id)
        except FileNotFoundError:
            handoff = None
        except (OSError, ValueError):
            raise ValueError(f"Could not read {HANDOFF_FILE} for session {session_id}.") from None
        source = self.read_session(session_id)
        return self.create_session(source.guardian, tool, account, folder or source.folder, source=source, handoff=handoff, open_chat=open_chat)

    def rename_session(self, prefix: str, title: str, *, list_command: str = "legion session list", by_owner: bool = True) -> Session | None:
        from legion.services.sessions._session import validate_title

        validate_title(title)
        prefix = prefix.lower()
        hint = f"Run {list_command} to see the short IDs."
        if not re.fullmatch(r"[0-9a-f]{1,4}", prefix):
            raise ValueError(f"Use a short session ID. {hint}")
        root = self.sessions_folder()
        if not by_owner or (len(prefix) == 4 and (not owner_path_safe(root, self.home) or lexists(root / prefix))):
            session_id = prefix
        else:
            matches = [session.id for session in self.list_sessions(lambda _message: None) if session.id.startswith(prefix)]
            if not matches:
                raise ValueError(f"No session matches {prefix}. {hint}")
            if len(matches) > 1:
                raise ValueError(f"{prefix} matches several sessions. {hint}")
            session_id = matches[0]

        def rename(session: Session) -> Session:
            if not by_owner and session.title_by_owner:
                raise ValueError("The owner set this title. Ask the owner to rename the session.")
            return replace(session, title=title, title_by_owner=by_owner)

        return self.edit_session(session_id, rename)

    def _handoff_path(self, session_id: str) -> Path:
        from legion.services.sessions._session_handoff import HANDOFF_FILE

        if not SHORT_ID.fullmatch(session_id):
            raise ValueError("Use the four-character short session ID.")
        return self.sessions_folder() / session_id / HANDOFF_FILE

    def _check_handoff_file(self, path: Path) -> None:
        if not owner_path_safe(path, self.home) or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError("Use a regular handoff file and remove any link in its path.")

    def read_handoff(self, session_id: str) -> SessionHandoff:
        from legion.services.sessions._session_handoff import SessionHandoff

        path = self._handoff_path(session_id)

        text = None
        try:
            data = self._read_handoff_bytes(session_id, limit=_HANDOFF_MAX_BYTES + 1)
            text = data.decode("utf-8")
            _check_size(data)
            if not text:
                return SessionHandoff(path, "empty", text)
            return SessionHandoff(path, "ok", text, _handoff_now(text))
        except FileNotFoundError:
            return SessionHandoff(path, "missing")
        except OSError:
            return SessionHandoff(path, "unreadable")
        except UnicodeDecodeError as error:
            return SessionHandoff(path, "damaged", error.object.decode("utf-8", errors="replace"))
        except ValueError as error:
            return SessionHandoff(path, "damaged", text, repair=f"The session that owns it can fix the file. {error}")

    def save_handoff(self, session_id: str, text: str, *, tags: dict[str, str]) -> dict[str, str]:
        from legion.core._text import text_tag
        from legion.services.sessions._session import CALL_ID_PATTERN
        from legion.services.sessions._session_handoff import HANDOFF_FILE

        seen = tags.get(HANDOFF_FILE)
        if seen is None:
            raise HandoffTagRequiredError

        path = self._handoff_path(session_id)
        try:
            data = text.encode("utf-8")
        except UnicodeError:
            raise ValueError("Use valid UTF-8 text for the handoff.") from None
        _check_size(data)
        _handoff_now(text)
        # A call ID lets a chat act as that session. Keep it out of handoffs other sessions can read.
        if CALL_ID_PATTERN.search(text):
            raise ValueError("Use short session IDs in the handoff. Remove any call IDs.")
        try:
            if self.session_removed(session_id):
                raise FileChangedError
            with suppress(FileNotFoundError):
                self._check_handoff_file(path)

            def current() -> bool:
                return self.read_handoff(session_id).tags.get(HANDOFF_FILE) == seen and not self.session_removed(session_id)

            if not path.parent.is_dir():
                raise FileNotFoundError
            retry_busy(lambda: atomic_write_bytes(path, data, keep_mode=False, verify=current))
        except FileChangedError:
            raise
        except PermissionError:
            raise ValueError(f"Could not save the handoff at {path}. Retry the save. If it still fails, check file access and close any program holding it open.") from None
        except (OSError, ValueError):
            raise ValueError(f"Could not save the handoff at {path}. Check that the session folder and file are writable and free of links.") from None
        return {HANDOFF_FILE: text_tag(text)}

    def _read_handoff_bytes(self, session_id: str, *, limit: int = -1) -> bytes:
        path = self._handoff_path(session_id)

        def read() -> bytes:
            self._check_handoff_file(path)
            with path.open("rb") as stream:
                return stream.read(limit)

        return retry_busy(read)
