import os
import re
import stat
from collections.abc import Callable
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from legion.core._atomic_write import FileChangedError, atomic_write_bytes, retry_busy
from legion.core._home import (
    is_under,
    legion_home,
    link_refusal,
    owner_path_safe,
    repository_notes_path,
    resolve_directory,
    settings_path,
)
from legion.core._knowledge_index import knowledge_hub
from legion.core._launch_record import GuardianLaunch, is_member
from legion.core._place import Place, find_place
from legion.core._text import (
    OVERRIDES_HEADING,
    markdown_headings,
    outside_fences,
)
from legion.services.context._context import overseer_pack
from legion.services.context._pack import KNOWLEDGE_CANDIDATES, ContextPack
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.repository import _guard
from legion.services.repository._repository import (
    MISSING_REPOSITORY_SETUP,
    RepositoryError,
    repository_mode,
    require_context,
    require_launch,
)
from legion.services.sessions._launch_session import current_guardian_launch
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore
from legion.services.status._takeover import WORKFLOW
from legion.services.strategy import _activity

MemoryScope = Literal["repo", "guardian", "global", "team", "knowledge"]


class MemoryReceipt(BaseModel):
    status: Literal["saved", "skipped"]
    scope: MemoryScope
    path: str


@dataclass(frozen=True)
class _Destination:
    path: Path
    root: Path
    heading: str | None
    may_create: bool = False


def _destination(repo: Path, home: Path, guardian: str, scope: MemoryScope, *, guardian_store: GuardianStore) -> _Destination:
    if scope in ("repo", "team"):
        mode = repository_mode(repo)
        if mode == "none" and not (repo / ".legion").is_dir():
            raise RepositoryError(MISSING_REPOSITORY_SETUP)
        if scope == "team" and mode != "Shared":
            raise RepositoryError("The team scope requires a repository in Shared mode.")
        if mode == "none":
            raise RepositoryError(MISSING_REPOSITORY_SETUP)
        if scope == "team" or mode == "Private":
            return _Destination(repo / WORKFLOW, repo, "Repository choices")
        return _Destination(repository_notes_path(home, repo), home, "Repository choices", may_create=True)
    if scope == "global":
        notes = settings_path(home).with_name("notes.md")
        return _Destination(notes, home, "Working preferences and lessons")
    if scope == "guardian":
        try:
            notes = guardian_store.guardian_notes(guardian)
        except ValueError as error:
            raise RepositoryError(str(error)) from None
        return _Destination(notes, home, None, may_create=True)

    path = home / KNOWLEDGE_CANDIDATES
    hub = knowledge_hub(str(home))
    if hub is not None and is_under(path, resolve_directory(hub)):
        raise RepositoryError("The lesson-candidates file must be outside the knowledge hub.")
    return _Destination(path, home, None, may_create=True)


def _with_memory(source: str, heading: str | None, text: str) -> str | None:
    lines = source.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in source else "\n"
    entry = f"- {datetime.now(UTC).date()} — {text}{newline}"
    start, end = 0, len(lines)
    visible = outside_fences(lines)
    headings = markdown_headings(visible)
    if heading is not None:
        matches = [index for index, (level, title) in headings.items() if level == 2 and title == heading]
        if len(matches) > 1:
            raise RepositoryError(f'More than one "{heading}" section exists. Keep one section and retry.')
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
    suffix = "".join(lines[end:])
    if end in headings:
        suffix = newline + suffix
    return prefix + entry + suffix


def _read_destination(path: Path, root: Path, *, may_create: bool) -> bytes | None:
    if not owner_path_safe(path, root):
        raise RepositoryError(link_refusal(path))
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            raise RepositoryError(f"{path} must be a regular file.")
        return path.read_bytes()
    except FileNotFoundError:
        if may_create:
            return None
        raise RepositoryError(f"{path} is missing. Restore the file and retry.") from None


def _keep_read_current(
    home: Path,
    receipt: GuardianLaunch,
    place: Place | None,
    reads: Reads,
    generation: str,
    previous: ContextPack | None,
    path: Path,
    original: str | None,
    updated: str,
    *,
    guardian_store: GuardianStore,
    session_store: SessionStore,
) -> None:
    if previous is None or previous.unreadable:
        return
    # The note is already saved. If the read changed meanwhile, leave the next check to ask for it.
    with suppress(OSError, ValueError):
        current = overseer_pack(home, receipt, place, guardian_store=guardian_store, session_store=session_store)
        if current.matches_note_save(previous, path, original, updated):
            reads.record(place.key if place else "", current.read_tag, generation, previous_tag=previous.read_tag)


def _check_note(text: str, scope: MemoryScope, override: bool) -> None:
    if text.splitlines() != [text] or not text.strip() or "\0" in text:
        raise RepositoryError("Remember requires one non-empty line of text.")
    if override and scope not in ("repo", "global"):
        raise RepositoryError("Overrides can only be saved to personal notes (repo or global).")


def _same_launch(home: Path, receipt: GuardianLaunch, *, session_store: SessionStore) -> bool:
    with suppress(ValueError):
        return current_guardian_launch(home, receipt, session_store=session_store) == receipt
    return False


def remember(
    folder: Path,
    home: Path | None,
    text: str,
    scope: MemoryScope,
    caller: GuardianLaunch | None,
    *,
    override: bool = False,
    warn: Callable[[str], None] | None = None,
    guardian_store: GuardianStore,
    session_store: SessionStore,
) -> MemoryReceipt:
    if is_member(os.environ):
        raise RepositoryError("Legion members cannot save shared memory.")
    home = resolve_directory(legion_home(home))
    receipt = require_launch(caller, folder)
    place = find_place(folder, home)
    repo = place.worktree if scope == "team" else place.main
    _check_note(text, scope, override)

    destination = _destination(repo, home, receipt.guardian, scope, guardian_store=guardian_store)
    path, root = destination.path, destination.root
    heading = OVERRIDES_HEADING if override else destination.heading

    def authorized() -> bool:
        if scope == "guardian" and not guardian_store.guardian_profile(receipt.guardian).is_file():
            raise RepositoryError(f"Guardian {receipt.guardian} has no profile.")
        return _same_launch(home, receipt, session_store=session_store)

    try:
        repository_guard = _guard.guard(repo) if place.sealed else nullcontext()
        with repository_guard as guard:
            if not authorized():
                raise RepositoryError("The Guardian launch receipt changed while waiting to save shared memory.")
            note_place = place if scope in ("repo", "team") else None
            require_context(note_place.worktree if note_place else None, home, receipt, guardian_store=guardian_store, session_store=session_store)
            reads = Reads(home, receipt, session_store=session_store)
            generation = reads.generation
            previous = overseer_pack(home, receipt, note_place, guardian_store=guardian_store, session_store=session_store) if scope != "knowledge" else None

            def read_note() -> bytes | None:
                return _read_destination(path, root, may_create=destination.may_create)

            def unchanged(original: bytes | None) -> bool:
                return authorized() and read_note() == original

            last_source: str | None = None
            last_updated: str | None = None
            while authorized():
                original = retry_busy(read_note)
                source = (original or b"").decode("utf-8-sig")
                updated = _with_memory(source, heading, text.strip())
                if updated is None:
                    if last_updated is None:
                        return MemoryReceipt(status="skipped", scope=scope, path=str(path))
                    break

                encoding = "utf-8-sig" if original and original.startswith(b"\xef\xbb\xbf") else "utf-8"
                saved = updated.encode(encoding)
                try:
                    retry_busy(partial(atomic_write_bytes, path, saved, verify=partial(unchanged, original)))
                except FileChangedError:
                    continue
                last_source = source if original is not None else None
                last_updated = updated
            else:
                raise RepositoryError("The Guardian launch receipt changed while saving shared memory.")
            _keep_read_current(home, receipt, note_place, reads, generation, previous, path, last_source, last_updated, guardian_store=guardian_store, session_store=session_store)
            if guard is not None:
                warning = _activity.note(repo, home, guard, f"notes: saved to {scope}", receipt.guardian)
                if warning and warn is not None:
                    warn(warning)
    except _guard.GuardBusyError:
        raise
    except (OSError, UnicodeError) as error:
        raise RepositoryError(f"Could not save shared memory: {error}") from None
    return MemoryReceipt(status="saved", scope=scope, path=str(path))
