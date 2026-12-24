import stat
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from legion.core._atomic_write import FileChangedError, atomic_write_bytes, retry_busy
from legion.core._home import owner_path_safe
from legion.core._pack import text_tag
from legion.core._session import CALL_ID_PATTERN
from legion.core._session_store import SHORT_ID, session_removed, sessions_folder
from legion.core._text import markdown_headings, outside_fences

type HandoffState = Literal["ok", "missing", "empty", "damaged", "unreadable"]
_MAX_BYTES = 1024 * 1024
HANDOFF_FILE = "handoff.md"
_RESTORE = "Restore a regular UTF-8 file beginning with `## Now`."


@dataclass(frozen=True)
class SessionHandoff:
    path: Path
    state: HandoffState
    text: str | None = None
    now: str = ""
    repair: str = ""

    @property
    def tags(self) -> dict[str, str]:
        if self.state == "missing":
            return {HANDOFF_FILE: "none"}
        return {HANDOFF_FILE: text_tag(self.text)} if self.text is not None else {}

    @property
    def message(self) -> str:
        if self.state == "damaged":
            return f"Session {self.path.parent.name} has a damaged handoff at {self.path}. {self.repair or _RESTORE}"
        if self.state == "unreadable":
            return f"Could not read the handoff at {self.path}. Retry the read. If it still fails, check access to the file."
        if self.state == "missing":
            return "No handoff saved for this session."
        if self.state == "empty":
            return "This session's handoff is empty."
        return self.now or "This session's Now section is empty."


def _path(home: Path, session_id: str) -> Path:
    if not SHORT_ID.fullmatch(session_id):
        raise ValueError("Use the four-character short session ID.")
    return sessions_folder(home) / session_id / HANDOFF_FILE


def _check_file(path: Path, home: Path) -> None:
    if not owner_path_safe(path, home) or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Use a regular handoff file and remove any link in its path.")


def read_handoff_bytes(home: Path, session_id: str, *, limit: int = -1) -> bytes:
    path = _path(home, session_id)

    def read() -> bytes:
        _check_file(path, home)
        with path.open("rb") as stream:
            return stream.read(limit)

    return retry_busy(read, lambda error: error)


def _check_size(data: bytes) -> None:
    if len(data) > _MAX_BYTES:
        raise ValueError("Shorten the whole handoff to at most 1 MiB (1,048,576 UTF-8 bytes). Remove completed detail or move it to the repository's history.")


def _now(text: str) -> str:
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


def read_handoff(home: Path, session_id: str) -> SessionHandoff:
    path = _path(home, session_id)

    text = None
    try:
        data = read_handoff_bytes(home, session_id, limit=_MAX_BYTES + 1)
        text = data.decode("utf-8")
        _check_size(data)
        if not text:
            return SessionHandoff(path, "empty", text)
        return SessionHandoff(path, "ok", text, _now(text))
    except FileNotFoundError:
        return SessionHandoff(path, "missing")
    except OSError:
        return SessionHandoff(path, "unreadable")
    except UnicodeDecodeError as error:
        return SessionHandoff(path, "damaged", error.object.decode("utf-8", errors="replace"))
    except ValueError as error:
        return SessionHandoff(path, "damaged", text, repair=f"The session that owns it can fix the file. {error}")


def save_handoff(home: Path, session_id: str, text: str, *, verify: Callable[[], bool] | None = None) -> None:
    path = _path(home, session_id)
    try:
        data = text.encode("utf-8")
    except UnicodeError:
        raise ValueError("Use valid UTF-8 text for the handoff.") from None
    _check_size(data)
    _now(text)
    # A call ID lets a chat act as that session. Keep it out of handoffs other sessions can read.
    if CALL_ID_PATTERN.search(text):
        raise ValueError("Use short session IDs in the handoff. Remove any call IDs.")
    try:
        if session_removed(home, session_id):
            raise FileChangedError
        with suppress(FileNotFoundError):
            _check_file(path, home)

        def current() -> bool:
            return (verify is None or verify()) and not session_removed(home, session_id)

        if not path.parent.is_dir():
            raise FileNotFoundError
        retry_busy(lambda: atomic_write_bytes(path, data, keep_mode=False, verify=current), lambda error: error)
    except FileChangedError:
        raise
    except PermissionError:
        raise ValueError(f"Could not save the handoff at {path}. Retry the save. If it still fails, check file access and close any program holding it open.") from None
    except (OSError, ValueError):
        raise ValueError(f"Could not save the handoff at {path}. Check that the session folder and file are writable and free of links.") from None
