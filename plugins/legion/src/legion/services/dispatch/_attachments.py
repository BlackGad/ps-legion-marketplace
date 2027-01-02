# Snapshot the named and the agreed files outside the checkout for one dispatch.

import hashlib
import json
import os
import re
import stat
import sys
import tarfile
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO
from uuid import uuid4

from legion.core import _files
from legion.core import _home
from legion.core._attachment_inbox import DELIVERY_FAILED, INBOX, portable_name
from legion.core._regular_file import NotRegularFileError, open_regular, plain_local_path

WARNING_BYTES = 1024**3
_CHUNK_BYTES = 1024**2
PROGRESS_SECONDS = 3
_DIRECTORY = re.compile(r"attachments-[a-f0-9]{32}")
_PREPARE_FAILED = "Could not prepare the private attachment inbox outside the repository."
_CLEANUP_FAILED = "Could not safely remove the private attachment inbox."


class AttachmentError(Exception):
    pass


@dataclass
class Snapshot:
    metadata: dict[str, object] = field(default_factory=dict)
    reserved: bool = False


def identity(sources: list[Path]) -> str | None:
    if not sources:
        return None
    # Path normalizes separators without resolving links or folding parent traversal.
    paths = sorted(os.path.normcase(str(source)) for source in sources)
    return hashlib.sha256(json.dumps(paths).encode("ascii")).hexdigest()


def _portable_path(source: Path) -> bool:
    return plain_local_path(source) and portable_name(source.name)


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
    try:
        with open_regular(source, stop_root=stop_root) as opened:
            yield opened
    except NotRegularFileError:
        raise AttachmentError(error) from None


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


def _checked_root(home: Path, name: object, error: str) -> Path:
    if not isinstance(name, str) or not _DIRECTORY.fullmatch(name):
        raise AttachmentError(error)
    root = _home.full_path(_home.run_folder(home) / name)
    try:
        if not _home.owner_path_safe(root / INBOX, home):
            raise AttachmentError(error)
    except (OSError, ValueError):
        raise AttachmentError(error) from None
    return root


def inbox_path(home: Path, name: object) -> Path | None:
    if name is None:
        return None
    inbox = _checked_root(home, name, DELIVERY_FAILED) / INBOX
    try:
        if not inbox.is_dir():
            raise AttachmentError(DELIVERY_FAILED)
    except OSError:
        raise AttachmentError(DELIVERY_FAILED) from None
    return inbox


def remove(home: Path, name: object) -> None:
    root = _checked_root(home, name, _CLEANUP_FAILED)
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
                _files.delete_file(entry)
            _files.delete_folder(inbox)
        _files.delete_folder(root)
    except OSError:
        raise AttachmentError(_CLEANUP_FAILED) from None


def try_remove(home: Path, name: object) -> bool:
    try:
        remove(home, name)
    except AttachmentError:
        return False
    return True


@contextmanager
def stage(home: Path, repo: Path, worktree: Path, sources: list[Path], *, agreed: Sequence[tuple[Path, str]] = (), progress: Callable[[str], None] | None = None) -> Iterator[Snapshot]:
    snapshot = Snapshot()
    fingerprint = identity(sources)
    if fingerprint is None and not agreed:
        yield snapshot
        return
    name = f"attachments-{uuid4().hex}"
    root = _checked_root(home, name, _PREPARE_FAILED)
    try:
        resolved = _home.resolve_directory(root)
        if any(_home.is_under(resolved, _home.resolve_directory(checkout), allow_equal=True) for checkout in (repo, worktree)):
            raise AttachmentError(_PREPARE_FAILED)
        root.mkdir(mode=0o700, parents=True)
    except (OSError, ValueError):
        raise AttachmentError(_PREPARE_FAILED) from None
    try:
        metadata = _populate(root / INBOX, sources, agreed, progress or _stderr_progress)
        snapshot.metadata = {"attachment_directory": name, **metadata}
        if fingerprint:
            snapshot.metadata["attachment_identity"] = fingerprint
        yield snapshot
    finally:
        if not snapshot.reserved:
            with suppress(AttachmentError):
                remove(home, name)


def _populate(inbox: Path, sources: list[Path], agreed: Sequence[tuple[Path, str]], report: Callable[[str], None]) -> dict[str, object]:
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
        listed: dict[str, list[str]] = {}  # inbox name: its artifact and the file name there
        number = 0
        for pack, file in agreed:
            source = pack / file
            name = ""
            while not name or name.lower() in seen:
                number += 1
                name = re.sub(r"[^A-Za-z0-9._ -]", "-", f"agreed-{number}-{source.name}")
            if not portable_name(name):
                raise AttachmentError(_PREPARE_FAILED)
            size, progress_at = _copy(source, inbox / name, number, progress_at, report)
            total += size
            listed[name] = [pack.name, file]
        if os.name != "nt":
            inbox.chmod(0o555)
    except OSError:
        raise AttachmentError(_PREPARE_FAILED) from None
    metadata: dict[str, object] = {"agreed_files": listed} if listed else {}
    if total > WARNING_BYTES:
        metadata["attachment_warning"] = f"Warning: attachments exceed {WARNING_BYTES:,} bytes in total."
    return metadata


class _ArchiveReader:
    def __init__(self, source: IO[bytes], progress_at: float) -> None:
        self.source = source
        self.progress_at = progress_at

    def read(self, size: int = -1, /) -> bytes:
        block = self.source.read(size)
        self.progress_at = _progress(self.progress_at)
        return block


def add_to_archive(home: Path, files: list[Path], archive: tarfile.TarFile) -> None:
    print("Packing attachments for the member...", file=sys.stderr, flush=True)
    progress_at = time.monotonic() + PROGRESS_SECONDS
    seen: set[str] = set()
    for path in files:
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
