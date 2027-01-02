from __future__ import annotations

import json
import re
import stat
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from os import utime
from os.path import lexists
from pathlib import Path
from uuid import uuid4

from legion.core import _files
from legion.core._clear_folder import clear_folder
from legion.core._home import (
    is_reparse,
    owner_path_safe,
    repo_key,
    resolve_directory,
)
from legion.core._launch_record import LAUNCH_ID_PATTERN, SHORT_ID, GuardianLaunch
from legion.core._text import markdown_headings, outside_fences, text_tag
from legion.services.sessions._conversation import Conversation
from legion.services.sessions._session import CALL_ID_PATTERN, Session, validate_title
from legion.services.sessions._session_handoff import HANDOFF_FILE, SessionHandoff

_HANDOFF_MAX_BYTES = 1024 * 1024


@dataclass(frozen=True)
class SessionSnapshot:
    session: Session
    data: bytes


def _check_size(data: bytes) -> None:
    if len(data) > _HANDOFF_MAX_BYTES:
        raise ValueError("Shorten the whole handoff to at most 1 MiB (1,048,576 UTF-8 bytes). Remove completed detail or move it to the repository's history.")


def _handoff_now(text: str) -> str:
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


class OwnerTitleError(ValueError):
    pass


class SessionStore:
    def __init__(self, home: Path) -> None:
        self.home = home

    def sessions_folder(self) -> Path:
        return self.home / ".legion" / "sessions"

    def open_reads_path(self, session_id: str, conversation_id: str) -> Path:
        if not LAUNCH_ID_PATTERN.fullmatch(conversation_id):
            raise ValueError("invalid conversation ID")
        return self.sessions_folder() / session_id / "open.reads.d" / conversation_id

    def _record_path(self, session_id: str, file: str) -> Path:
        if not SHORT_ID.fullmatch(session_id):
            raise ValueError("invalid session ID")
        path = self.sessions_folder() / session_id / file
        if not owner_path_safe(path, self.home):
            raise ValueError(f"session {session_id}: {file} is linked or unreadable")
        return path

    def create_session(self, guardian: str, tool: str, account: str, folder: Path, *, open_chat: bool = False, thread: str = "") -> Session:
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
            session = Session(session_id, guardian, datetime.now(UTC))
            try:
                self._write_session(session)
                conversation = self.create_conversation(session_id, tool, account, folder, open_chat=open_chat, thread=thread)
                return replace(session, conversations=[conversation])
            except (OSError, ValueError):
                self._remove_unstarted_session(session_id)
                raise
        raise ValueError("no short session IDs available")

    def _write_session(self, session: Session, *, previous: bytes | None = None) -> None:
        path = self._record_path(session.id, "session.json")

        if not path.parent.is_dir():
            raise ValueError(f"session {session.id} is missing")
        data = {
            "id": session.id,
            "guardian": session.guardian,
            "created": session.created.isoformat(),
            "title": session.title,
            "title_by_owner": session.title_by_owner,
            "pinned": session.pinned,
        }

        def verify() -> bool:
            current = previous is None or _files.unchanged(path, previous)()
            self._record_path(session.id, "session.json")  # Raises if a link appeared in the path.
            return current

        _files.write_bytes(path, (json.dumps(data, indent=2) + "\n").encode(), keep_mode=False, verify=verify)

    def edit_session(self, session_id: str, edit: Callable[[Session], Session]) -> Session | None:
        while True:
            snapshot = self._read_session_snapshot(session_id)
            updated = edit(snapshot.session)
            if updated == snapshot.session:
                return None
            try:
                self._write_session(updated, previous=snapshot.data)
            except _files.FileChangedError:
                continue
            return updated

    def pin_session(self, session_id: str, pinned: bool) -> None:
        self.edit_session(session_id, lambda session: replace(session, pinned=pinned))

    def session_removed(self, session_id: str) -> bool:
        with suppress(ValueError):
            record = self._record_path(session_id, "session.json")
            return record.parent.is_dir() and not record.exists()
        return False

    def session_exists(self, session_id: str) -> bool:
        try:
            return stat.S_ISREG(self._record_path(session_id, "session.json").stat().st_mode)
        except FileNotFoundError:
            return False

    def delete(self, session_id: str) -> None:
        record = self._record_path(session_id, "session.json")
        clear_folder(record.parent, last=record.name)

    def discard_unstarted_session(self, session: Session) -> None:
        if self.session_removed(session.id):
            return
        if self.read(session.id) == session:
            self._remove_unstarted_session(session.id)
        else:
            self.discard_unstarted_conversation(session.id, session.conversations[0])

    def _remove_unstarted_session(self, session_id: str) -> None:
        self.delete(session_id)
        _files.delete_folder(self.sessions_folder() / session_id)

    def read(self, session_id: str) -> Session:
        session = self._read_session_snapshot(session_id).session
        problems: list[str] = []
        return replace(session, conversations=self._conversations(session_id, problems), problems=problems)

    def _read_session_snapshot(self, session_id: str) -> SessionSnapshot:
        try:
            path = self._record_path(session_id, "session.json")
            with _files.open_read(path) as record:
                raw = record.read()
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("id") != session_id:
                raise ValueError
            guardian, created = data["guardian"], data["created"]
            if not all(isinstance(value, str) and value for value in (guardian, created)):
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
            session = Session(session_id, guardian, created_at, title, title_by_owner, pinned)
            return SessionSnapshot(session, raw)
        except (ValueError, OSError, OverflowError, KeyError, RecursionError):
            raise ValueError(f"session {session_id} is missing or unreadable") from None

    def session_ids(self) -> list[str]:
        root = self.sessions_folder()
        if not owner_path_safe(root, self.home):
            return []
        try:
            return sorted(path.name for path in root.iterdir() if SHORT_ID.fullmatch(path.name))
        except OSError:
            return []

    # `warn` gets the records that name no session. A session carries its own problems.
    def list_sessions(self, warn: Callable[[str], None], *, include: Callable[[Path], bool] | None = None) -> list[Session]:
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
                    if include is not None and not include(path):
                        continue
                    record.lstat()
                    sessions.append(self.read(path.name))
                except (FileNotFoundError, NotADirectoryError):
                    continue
                except (OSError, ValueError):
                    warn(f"session {path.name} record is unreadable; check or restore {record}")
        except FileNotFoundError:
            pass
        except OSError:
            warn(f"sessions folder is unreadable; check access to {root}")
        return sorted(sessions, key=lambda session: (session.last_activity, session.id), reverse=True)

    def _conversation_path(self, session_id: str, conversation_id: str) -> Path:
        if not LAUNCH_ID_PATTERN.fullmatch(conversation_id):
            raise ValueError("invalid conversation ID")
        return self._record_path(session_id, f"conversations/{conversation_id}.json")

    def _conversations(self, session_id: str, problems: list[str]) -> list[Conversation]:
        folder = self._record_path(session_id, "conversations")
        conversations = []
        try:
            paths = list(folder.iterdir())
        except FileNotFoundError:
            return []
        except OSError:
            problems.append(f"session {session_id} conversation folder is unreadable at {folder}")
            return []
        for path in paths:
            if not path.match("*.json"):
                continue
            try:
                conversations.append(Conversation.read(self._conversation_path(session_id, path.stem)))
            except FileNotFoundError:
                continue
            except (OSError, ValueError, OverflowError, RecursionError):
                problems.append(f"session {session_id} conversation record is unreadable; check or restore {path}")
        return sorted(conversations, key=lambda item: (item.last_activity, item.created, item.id), reverse=True)

    def create_conversation(self, session_id: str, tool: str, account: str, folder: Path, *, open_chat: bool = False, thread: str = "") -> Conversation:
        record = self._record_path(session_id, "session.json")
        if not record.is_file():
            raise ValueError(f"session {session_id} is missing")
        now = datetime.now(UTC)
        conversation = Conversation(uuid4().hex, account, tool, resolve_directory(folder), now, now, thread, uuid4().hex if open_chat else "")
        path = self._conversation_path(session_id, conversation.id)
        conversation.write(path, verify=record.is_file)
        return replace(conversation, last_activity=datetime.fromtimestamp(path.stat().st_mtime, UTC))

    def discard_unstarted_conversation(self, session_id: str, conversation: Conversation) -> None:
        with suppress(FileNotFoundError, _files.FileChangedError):
            path = self._conversation_path(session_id, conversation.id)
            _files.delete_file(path, missing_ok=True, verify=lambda: Conversation.read(path) == conversation and self._conversation_path(session_id, conversation.id) == path)

    def touch_conversation(self, session_id: str, conversation_id: str) -> None:
        if session_id and conversation_id:
            with suppress(OSError, ValueError):
                utime(self._conversation_path(session_id, conversation_id), None)

    def save_conversation_thread(self, session_id: str, conversation_id: str, thread: str) -> None:
        path = self._conversation_path(session_id, conversation_id)
        with suppress(FileNotFoundError):
            conversation = replace(Conversation.read(path), thread=thread)
            conversation.write(path, verify=path.is_file)

    def _conversation_projects_folder(self, launch: GuardianLaunch) -> Path:
        self._conversation_path(launch.session_id, launch.conversation_id)
        # Console conversation records can be reused for a fresh tool thread. Without a
        # thread, the launch is the only identity we can use. An open chat keeps that ID.
        scope = sha256(launch.thread.encode()).hexdigest() if launch.thread else launch.launch_id
        if not launch.thread and not LAUNCH_ID_PATTERN.fullmatch(scope):
            raise ValueError("invalid launch ID")
        return self._record_path(launch.session_id, f"projects/{launch.conversation_id}/{scope}")

    def _project_generation(self, marker: Path) -> str:
        if owner_path_safe(marker, self.home):
            try:
                generation = _files.read_text(marker)
            except FileNotFoundError:
                return ""
            if LAUNCH_ID_PATTERN.fullmatch(generation):
                return generation
        raise ValueError(f"Repair the conversation project file at {marker}.")

    def shorten_conversation_projects(self, launch: GuardianLaunch) -> None:
        folder = self._conversation_projects_folder(launch)
        pending = folder / "pending"
        conversation = self._conversation_path(launch.session_id, launch.conversation_id)
        if folder.is_dir() and owner_path_safe(pending, self.home):
            _files.write_bytes(pending, uuid4().hex.encode(), keep_mode=False, verify=conversation.is_file)

    def add_conversation_project(self, launch: GuardianLaunch, project: Path) -> None:
        with suppress(OSError, ValueError):
            folder = self._conversation_projects_folder(launch)
            pending = self._project_generation(folder / "pending")
            current = self._project_generation(folder / "current")
            path = folder / (pending or current) / f"{repo_key(project)}.txt"
            if not owner_path_safe(path, self.home):
                return
            conversation = self._conversation_path(launch.session_id, launch.conversation_id)
            data = str(project).encode()
            if _files.read_if_present(path) != data:
                _files.write_bytes(path, data, keep_mode=False, verify=conversation.is_file)
            if pending and pending != current:
                # Keep the old set visible until the next set has its first project.
                _files.write_bytes(
                    folder / "current",
                    pending.encode(),
                    keep_mode=False,
                    verify=lambda: conversation.is_file() and self._project_generation(folder / "pending") == pending,
                )

    def conversation_projects(self, launch: GuardianLaunch, damaged: list[str]) -> list[Path]:
        folder = self._conversation_projects_folder(launch)
        folder /= self._project_generation(folder / "current")
        if not owner_path_safe(folder, self.home):
            raise ValueError(f"Repair the conversation project folder at {folder}.")
        projects = []
        with suppress(FileNotFoundError):
            for path in folder.iterdir():
                if path.suffix != ".txt":
                    continue
                try:
                    if not owner_path_safe(path, self.home):
                        raise ValueError("linked project record")
                    project = Path(_files.read_text(path))
                    if not project.is_absolute():
                        raise ValueError("invalid project record")
                    if is_reparse(project):
                        continue
                    if repo_key(project) != path.stem:
                        raise ValueError("invalid project record")
                    projects.append(project)
                except FileNotFoundError:
                    continue
                except (OSError, ValueError, RuntimeError):
                    damaged.append(f"Repair the conversation project file at {path}.")
        return projects

    def rename_session(self, prefix: str, title: str, *, list_command: str = "legion session list", by_owner: bool = True) -> Session | None:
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
                raise OwnerTitleError("The owner set this title. Ask the owner to rename the session.")
            return replace(session, title=title, title_by_owner=by_owner)

        return self.edit_session(session_id, rename)

    def _handoff_path(self, session_id: str) -> Path:
        if not SHORT_ID.fullmatch(session_id):
            raise ValueError("Use the four-character short session ID.")
        return self.sessions_folder() / session_id / HANDOFF_FILE

    def _check_handoff_file(self, path: Path) -> None:
        if not owner_path_safe(path, self.home) or not stat.S_ISREG(path.stat().st_mode):
            raise ValueError("Use a regular handoff file and remove any link in its path.")

    def read_handoff(self, session_id: str) -> SessionHandoff:
        path = self._handoff_path(session_id)

        def read() -> bytes:
            self._check_handoff_file(path)
            with path.open("rb") as stream:
                return stream.read(_HANDOFF_MAX_BYTES + 1)

        text = None
        whole = True
        try:
            data = _files.when_free(read)
            whole = len(data) <= _HANDOFF_MAX_BYTES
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
            return SessionHandoff(path, "damaged", error.object.decode("utf-8", errors="replace"), whole=False)
        except ValueError as error:
            return SessionHandoff(path, "damaged", text, repair=f"The session that owns it can fix the file. {error}", whole=whole)

    def save_handoff(self, session_id: str, text: str, *, tags: dict[str, str]) -> dict[str, str]:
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
                raise _files.FileChangedError
            with suppress(FileNotFoundError):
                self._check_handoff_file(path)

            def current() -> bool:
                return self.read_handoff(session_id).tags.get(HANDOFF_FILE) == seen and not self.session_removed(session_id)

            if not path.parent.is_dir():
                raise FileNotFoundError
            _files.write_bytes(path, data, keep_mode=False, verify=current)
        except _files.FileChangedError:
            raise
        except (OSError, ValueError) as error:
            if isinstance(error, PermissionError):
                hint = "Retry the save. If it still fails, check file access and close any program holding it open."
            else:
                hint = "Check that the session folder and file are writable and free of links."
            raise ValueError(f"Could not save the handoff at {path}. {hint}") from None
        return {HANDOFF_FILE: text_tag(text)}
