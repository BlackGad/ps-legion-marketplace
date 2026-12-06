# Snapshot explicitly named files outside the checkout for one dispatch.

import hashlib
import json
import os
import re
import stat
import sys
import tarfile
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO
from uuid import uuid4

from legion.core import _home
from legion.core._attachment_inbox import (
    DELIVERY_FAILED,
    INBOX,
    portable_name,
    windows_device_name,
)

WARNING_BYTES = 1024**3
_CHUNK_BYTES = 1024**2
PROGRESS_SECONDS = 3
_DIRECTORY = re.compile(r"attachments-[a-f0-9]{32}")
_PREPARE_FAILED = "Could not prepare the private attachment inbox outside the repository."
_CLEANUP_FAILED = "Could not remove the private attachment inbox. Remove the leftover files in the run's attachment folder, then close again."


class AttachmentError(Exception):
    pass


@dataclass
class Snapshot:
    metadata: dict[str, str] = field(default_factory=dict)
    reserved: bool = False


def identity(sources: list[Path]) -> str | None:
    if not sources:
        return None
    # Path normalizes separators without resolving links or folding parent traversal.
    paths = sorted(os.path.normcase(str(source)) for source in sources)
    return hashlib.sha256(json.dumps(paths).encode("ascii")).hexdigest()


def _portable_path(source: Path) -> bool:
    if source.anchor.startswith(("//", "\\\\")):
        return False
    for part in source.parts[1:]:
        if part == ".." or any(char in part for char in (":", "\\", "\0")):
            return False
        if os.name == "nt" and (part.endswith((".", " ")) or windows_device_name(part)):
            return False
    return portable_name(source.name)


def _regular(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _open_readonly(name: str, flags: int) -> int:
    return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _stderr_progress(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def _progress(deadline: float, report: Callable[[str], None] = _stderr_progress) -> float:
    now = time.monotonic()
    if now >= deadline:
        report("Still copying attachments...")
        return now + PROGRESS_SECONDS
    return deadline


@contextmanager
def _open_regular(source: Path, error: str, *, stop_root: Path | None = None) -> Iterator[tuple[IO[bytes], int]]:
    with ExitStack() as handles:
        try:
            root = Path(source.anchor) if stop_root is None else stop_root
            if (stop_root is None and _home.is_reparse(root)) or not _home.owner_path_safe(source, root):
                raise AttachmentError(error)
            original = source.lstat()
            if not _regular(original):
                raise AttachmentError(error)
            incoming = handles.enter_context(open(source, "rb", buffering=0, opener=_open_readonly))
            opened = os.fstat(incoming.fileno())
            if not _regular(opened) or not os.path.samestat(original, opened):
                raise AttachmentError(error)
        except (OSError, ValueError):
            raise AttachmentError(error) from None
        yield incoming, opened.st_size


def _copy(source: Path, output: Path, position: int, progress_at: float, report: Callable[[str], None]) -> tuple[int, float]:
    error = f"Attachment {position} must be a readable regular file at an absolute path without links."
    with _open_regular(source, error) as (incoming, size), output.open("xb") as outgoing:
        # Copy the length observed at open so a source being appended to cannot prolong the copy.
        remaining = size
        while remaining:
            chunk = incoming.read(min(remaining, _CHUNK_BYTES))
            if not chunk:
                raise AttachmentError(_PREPARE_FAILED)
            outgoing.write(chunk)
            remaining -= len(chunk)
            progress_at = _progress(progress_at, report)
    output.chmod(0o444)
    return size, _progress(progress_at, report)


def _checked_root(home: Path, repo: Path, worktree: Path, name: object, error: str) -> Path:
    if not isinstance(name, str) or not _DIRECTORY.fullmatch(name):
        raise AttachmentError(error)
    root = _home.full_path(_home.run_folder(home) / name)
    try:
        if not _home.owner_path_safe(root / INBOX, home):
            raise AttachmentError(error)
        resolved = _home.resolve_directory(root)
        if any(_home.is_under(resolved, _home.resolve_directory(checkout), allow_equal=True) for checkout in (repo, worktree)):
            raise AttachmentError(error)
    except (OSError, ValueError):
        raise AttachmentError(error) from None
    return root


def inbox_path(home: Path, repo: Path, worktree: Path, name: object) -> Path:
    inbox = _checked_root(home, repo, worktree, name, DELIVERY_FAILED) / INBOX
    try:
        if not inbox.is_dir():
            raise AttachmentError(DELIVERY_FAILED)
    except OSError:
        raise AttachmentError(DELIVERY_FAILED) from None
    return inbox


def remove(home: Path, repo: Path, worktree: Path, name: object) -> None:
    root = _checked_root(home, repo, worktree, name, _CLEANUP_FAILED)
    inbox = root / INBOX
    try:
        if not root.exists():
            return
        if any(entry != inbox for entry in root.iterdir()):
            raise AttachmentError(_CLEANUP_FAILED)
        if inbox.exists():
            entries = list(inbox.iterdir())
            for entry in entries:
                if _home.is_reparse(entry):
                    raise AttachmentError(_CLEANUP_FAILED)
                info = entry.lstat()
                # Unlinking a POSIX hard link leaves the other names and the file mode alone.
                if not stat.S_ISREG(info.st_mode) or (os.name == "nt" and info.st_nlink != 1):
                    raise AttachmentError(_CLEANUP_FAILED)
            if os.name != "nt":
                inbox.chmod(0o700)
            for entry in entries:
                if os.name == "nt":
                    entry.chmod(stat.S_IWRITE)
                entry.unlink()
            inbox.rmdir()
        root.rmdir()
    except OSError:
        raise AttachmentError(_CLEANUP_FAILED) from None


@contextmanager
def stage(home: Path, repo: Path, worktree: Path, sources: list[Path], *, progress: Callable[[str], None] | None = None) -> Iterator[Snapshot]:
    snapshot = Snapshot()
    fingerprint = identity(sources)
    if fingerprint is None:
        yield snapshot
        return
    # Earlier Windows Python versions ignore the owner-private directory mode.
    if os.name == "nt" and sys.version_info < (3, 12, 4):
        raise AttachmentError("Attachments on Windows need Python 3.12.4 or later; update legion's Python.")
    name = f"attachments-{uuid4().hex}"
    root = _checked_root(home, repo, worktree, name, _PREPARE_FAILED)
    try:
        root.mkdir(mode=0o700, parents=True)
    except OSError:
        raise AttachmentError(_PREPARE_FAILED) from None
    try:
        metadata = _populate(root / INBOX, sources, progress or _stderr_progress)
        snapshot.metadata = {"attachment_identity": fingerprint, "attachment_directory": name, **metadata}
        yield snapshot
    finally:
        if not snapshot.reserved:
            with suppress(AttachmentError):
                remove(home, repo, worktree, name)


def _populate(inbox: Path, sources: list[Path], report: Callable[[str], None]) -> dict[str, str]:
    total = 0
    seen: set[str] = set()
    try:
        inbox.mkdir()
        report("Copying attachments...")
        progress_at = time.monotonic() + PROGRESS_SECONDS
        for position, source in enumerate(sources, 1):
            if not source.is_absolute():
                raise AttachmentError(f"Attachment {position} must be a readable regular file at an absolute path without links.")
            if not _portable_path(source):
                raise AttachmentError(f"Attachment {position} needs a portable file name and path.")
            name = source.name.lower()
            if name in seen:
                raise AttachmentError(f"Attachment {position} repeats an inbox file name.")
            seen.add(name)
            size, progress_at = _copy(source, inbox / source.name, position, progress_at, report)
            total += size
        if os.name != "nt":
            inbox.chmod(0o555)
    except OSError:
        raise AttachmentError(_PREPARE_FAILED) from None
    if total > WARNING_BYTES:
        return {"attachment_warning": f"Warning: attachments exceed {WARNING_BYTES:,} bytes in total."}
    return {}


class _ArchiveReader:
    def __init__(self, source: IO[bytes], progress_at: float) -> None:
        self.source = source
        self.progress_at = progress_at

    def read(self, size: int = -1, /) -> bytes:
        block = self.source.read(size)
        self.progress_at = _progress(self.progress_at)
        return block


def add_to_archive(home: Path, inbox: Path, archive: tarfile.TarFile) -> None:
    print("Packing attachments for the Contained member...", file=sys.stderr, flush=True)
    progress_at = time.monotonic() + PROGRESS_SECONDS
    seen: set[str] = set()
    for path in inbox.iterdir():
        name = path.name.lower()
        if not portable_name(path.name) or name in seen:
            raise AttachmentError(DELIVERY_FAILED)
        seen.add(name)
        with _open_regular(path, DELIVERY_FAILED, stop_root=home) as (source, size):
            entry = tarfile.TarInfo(f"{INBOX}/{path.name}")
            entry.mode = 0o444
            entry.size = size
            reader = _ArchiveReader(source, progress_at)
            archive.addfile(entry, reader)
            progress_at = _progress(reader.progress_at)
    if not seen:
        raise AttachmentError(DELIVERY_FAILED)
