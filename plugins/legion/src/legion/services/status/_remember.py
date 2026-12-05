import re
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from filelock import FileLock, Timeout
from pydantic import BaseModel

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    is_under,
    legion_home,
    link_refusal,
    owner_path_safe,
    resolve_directory,
    run_folder,
    settings_path,
)
from legion.core._knowledge_index import knowledge_hub
from legion.core._launch_record import read_guardian_launch
from legion.services.repository import _lease
from legion.services.status._takeover import (
    KNOWLEDGE_CANDIDATES,
    WORKFLOW,
    overseer_authority,
    overseer_repository,
)

MemoryScope = Literal["repo", "global", "knowledge"]
OPERATION = "Remember"
LOCK_SECONDS = 5


class MemoryReceipt(BaseModel):
    status: Literal["saved", "skipped"]
    scope: MemoryScope
    path: str


def _outside_fences(lines: list[str]) -> dict[int, str]:
    visible: dict[int, str] = {}
    fence = ""
    for index, line in enumerate(lines):
        if marker := re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line):
            run, tail = marker.groups()
            if not fence:
                fence = run
            elif run.startswith(fence) and not tail.strip():
                fence = ""
        elif not fence:
            visible[index] = line
    return visible


def _with_memory(source: str, heading: str | None, text: str) -> str | None:
    lines = source.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in source else "\n"
    entry = f"- {datetime.now(UTC).date()} — {text}{newline}"
    start, end = 0, len(lines)
    visible = _outside_fences(lines)
    if heading is not None:
        headings = {index: match.groups() for index, line in visible.items() if (match := re.match(r"^ {0,3}(#{1,6})[ \t]+(.*)$", line))}
        matches = [index for index, (level, title) in headings.items() if level == "##" and re.sub(r"[ \t]+#+$", "", title.rstrip()) == heading]
        if len(matches) > 1:
            raise _lease.LeaseError(f'More than one "{heading}" section exists. Keep one section and retry.')
        if not matches:
            separator = "" if not source else newline if source.endswith(("\n", "\r")) else newline * 2
            return f"{source}{separator}## {heading}{newline}{newline}{entry}"
        start = matches[0] + 1
        end = next((index for index in headings if index >= start), len(lines))

    for index, line in visible.items():
        if not start <= index < end:
            continue
        bullet = re.match(r"^ {0,3}[-+*][ \t]+(?:\d{4}-\d{2}-\d{2} — )?(.*)$", line)
        if bullet and bullet[1].strip() == text:
            return None
    while end > start and not lines[end - 1].strip():
        end -= 1
    prefix = "".join(lines[:end])
    if prefix and (end == start or not prefix.endswith(("\n", "\r"))):
        prefix += newline
    return prefix + entry + "".join(lines[end:])


def _read_destination(path: Path, root: Path, *, may_create: bool) -> bytes | None:
    if not owner_path_safe(path, root):
        raise _lease.LeaseError(link_refusal(path))
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise _lease.LeaseError(f"{path} must be a regular file.")
        return path.read_bytes()
    except FileNotFoundError:
        if may_create:
            return None
        raise _lease.LeaseError(f"{path} is missing. Restore the file and retry.") from None


def remember(folder: Path, home: Path | None, text: str, scope: MemoryScope, *, codex_thread: str | None = None) -> MemoryReceipt:
    repo = overseer_repository(folder, "save shared memory")
    home = resolve_directory(legion_home(home))
    current, receipt = overseer_authority(repo, home, OPERATION, codex_thread=codex_thread)
    if text.splitlines() != [text] or not text.strip() or "\0" in text:
        raise _lease.LeaseError("Remember requires one non-empty line of text.")

    root = repo if scope == "repo" else home
    if scope == "repo":
        path, heading = repo / WORKFLOW, "Repository choices"
        lock = repo / ".legion/temp/remember-workflow.lock"
    elif scope == "global":
        path, heading = settings_path(home).with_name("notes.md"), "Working preferences and lessons"
        lock = run_folder(home) / "remember-notes.lock"
    else:
        path, heading = home / KNOWLEDGE_CANDIDATES, None
        lock = run_folder(home) / "remember-knowledge.lock"
        hub = knowledge_hub(str(home))
        if hub is not None and is_under(path, resolve_directory(hub)):
            raise _lease.LeaseError("The lesson-candidates file must be outside the knowledge hub.")

    def authorized() -> bool:
        return _lease.state(repo, codex_thread=codex_thread) == current and read_guardian_launch(home, receipt.lease.launch_id) == receipt

    may_create = scope == "knowledge"
    try:
        if not owner_path_safe(lock, root):
            raise _lease.LeaseError(link_refusal(lock))
        with FileLock(lock, timeout=LOCK_SECONDS), _lease.guard(repo, timeout=LOCK_SECONDS):
            if not authorized():
                raise _lease.LeaseError("The overseer lease or launch receipt changed while waiting to save shared memory.")
            original = _read_destination(path, root, may_create=may_create)
            source = (original or b"").decode("utf-8-sig")
            updated = _with_memory(source, heading, text.strip())
            if updated is None:
                return MemoryReceipt(status="skipped", scope=scope, path=str(path))

            def unchanged() -> bool:
                try:
                    return authorized() and _read_destination(path, root, may_create=may_create) == original
                except _lease.LeaseError:
                    return False

            encoding = "utf-8-sig" if original and original.startswith(b"\xef\xbb\xbf") else "utf-8"
            atomic_write_bytes(path, updated.encode(encoding), verify=unchanged)
    except Timeout:
        raise _lease.LeaseError("The shared memory file is busy. Retry shortly.") from None
    except (OSError, UnicodeError) as error:
        raise _lease.LeaseError(f"Could not save shared memory: {error}") from None
    return MemoryReceipt(status="saved", scope=scope, path=str(path))
