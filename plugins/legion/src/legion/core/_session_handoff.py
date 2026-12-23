import stat
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe
from legion.core._session import CALL_ID_PATTERN
from legion.core._session_store import SHORT_ID, sessions_folder
from legion.core._text import markdown_headings, outside_fences

type HandoffState = Literal["ok", "missing", "empty", "damaged"]


@dataclass(frozen=True)
class SessionHandoff:
    path: Path
    state: HandoffState
    text: str | None = None
    now: str = ""

    @property
    def message(self) -> str:
        if self.state == "damaged":
            return (
                f"Session {self.path.parent.name} has a damaged handoff at {self.path}. "
                "Resolve any link or access problem, then restore a UTF-8 file beginning with `## Now` (at most 1 KiB for the section) or save a new handoff."
            )
        if self.state == "missing":
            return "No handoff saved for this session."
        if self.state == "empty":
            return "This session's handoff is empty."
        return self.now or "This session's Now section is empty."


def _path(home: Path, session_id: str) -> Path:
    if not SHORT_ID.fullmatch(session_id):
        raise ValueError("Use the four-character short session ID.")
    return sessions_folder(home) / session_id / "handoff.md"


def _check_file(path: Path, home: Path) -> None:
    if not owner_path_safe(path, home) or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Handoff path is linked or is not a regular file.")


def _now(text: str) -> str:
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "## Now":
        raise ValueError("Begin the handoff with `## Now` on the first line.")
    headings = markdown_headings(outside_fences([line.rstrip("\r\n") for line in lines]))
    end = next((index for index, (level, _) in headings.items() if index > 0 and level <= 2), len(lines))
    if len("".join(lines[:end]).encode("utf-8")) > 1024:
        raise ValueError("Shorten the `## Now` section to at most 1 KiB (1,024 UTF-8 bytes).")
    return "".join(lines[1:end]).strip()


def read_handoff(home: Path, session_id: str) -> SessionHandoff:
    path = _path(home, session_id)
    try:
        _check_file(path, home)
        text = path.read_bytes().decode("utf-8")
        if not text:
            return SessionHandoff(path, "empty", text)
        return SessionHandoff(path, "ok", text, _now(text))
    except FileNotFoundError:
        return SessionHandoff(path, "missing")
    except (OSError, ValueError):
        return SessionHandoff(path, "damaged")


def save_handoff(home: Path, session_id: str, text: str) -> None:
    path = _path(home, session_id)
    try:
        data = text.encode("utf-8")
    except UnicodeError:
        raise ValueError("Use valid UTF-8 text for the handoff.") from None
    _now(text)
    if CALL_ID_PATTERN.search(text):
        raise ValueError("Use short session IDs in the handoff. Remove any call IDs.")
    try:
        if not path.parent.is_dir():
            raise FileNotFoundError
        with suppress(FileNotFoundError):
            _check_file(path, home)
        atomic_write_bytes(path, data, keep_mode=False)
    except (OSError, ValueError):
        raise ValueError(f"Could not save the handoff at {path}. Check that the session folder and file are writable and free of links.") from None
