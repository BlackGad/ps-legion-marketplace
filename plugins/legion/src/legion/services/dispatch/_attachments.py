# Snapshot explicitly named files outside the checkout for one dispatch.

import hashlib
import json
import os
import re
import stat
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from legion.core import _home

WARNING_BYTES = 1024**3
_CHUNK_BYTES = 1024**2
_PROGRESS_SECONDS = 3
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._ -]{0,127}")
_DEVICE = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])", re.IGNORECASE)
_DIRECTORY = re.compile(r"attachments-[a-f0-9]{32}")
_PREPARE_FAILED = "Could not prepare the private attachment inbox outside the repository."
_DELIVERY_FAILED = "Could not deliver the attachment inbox to the member."
_CLEANUP_FAILED = "Could not remove the private attachment inbox."


class AttachmentError(Exception):
    pass


def identity(sources: list[Path]) -> str | None:
    if not sources:
        return None
    # Path normalizes separators without resolving links or folding parent traversal.
    paths = sorted(os.path.normcase(str(source)) for source in sources)
    return hashlib.sha256(json.dumps(paths).encode("ascii")).hexdigest()


def _portable_name(source: Path) -> bool:
    name = source.name
    return bool(_NAME.fullmatch(name) and not name.endswith((".", " ")) and not _DEVICE.fullmatch(name.partition(".")[0].rstrip()))


def _portable_path(source: Path) -> bool:
    if source.anchor.startswith(("//", "\\\\")):
        return False
    for part in source.parts[1:]:
        if part == ".." or any(char in part for char in (":", "\\", "\0")):
            return False
        if os.name == "nt" and (part.endswith((".", " ")) or _DEVICE.fullmatch(part.partition(".")[0].rstrip())):
            return False
    return _portable_name(source)


def _regular(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _open_readonly(name: str, flags: int) -> int:
    return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


def _progress(deadline: float) -> float:
    now = time.monotonic()
    if now >= deadline:
        print("Still copying attachments...", file=sys.stderr, flush=True)
        return now + _PROGRESS_SECONDS
    return deadline


def _copy(source: Path, output: Path, position: int, progress_at: float) -> tuple[int, float]:
    error = f"Attachment {position} must be a readable regular file at an absolute path without links."
    try:
        anchor = Path(source.anchor)
        if _home.is_reparse(anchor) or not _home.owner_path_safe(source, anchor):
            raise AttachmentError(error)
        original = source.lstat()
        if not _regular(original):
            raise AttachmentError(error)
        with open(source, "rb", buffering=0, opener=_open_readonly) as incoming:
            opened = os.fstat(incoming.fileno())
            if not _regular(opened) or not os.path.samestat(original, opened):
                raise AttachmentError(error)
            # Copy the length observed at open so a source being appended to cannot prolong the copy.
            remaining = opened.st_size
            try:
                with output.open("xb") as outgoing:
                    while remaining:
                        chunk = incoming.read(min(remaining, _CHUNK_BYTES))
                        if not chunk:
                            raise AttachmentError(_PREPARE_FAILED)
                        outgoing.write(chunk)
                        remaining -= len(chunk)
                        progress_at = _progress(progress_at)
            except OSError:
                raise AttachmentError(_PREPARE_FAILED) from None
    except (OSError, ValueError):
        raise AttachmentError(error) from None
    output.chmod(0o444)
    return opened.st_size, _progress(progress_at)


def _checked_root(home: Path, repo: Path, worktree: Path, name: object, error: str) -> Path:
    if not isinstance(name, str) or not _DIRECTORY.fullmatch(name):
        raise AttachmentError(error)
    root = _home.full_path(_home.run_folder(home) / name)
    try:
        anchor = Path(root.anchor)
        if _home.is_reparse(anchor) or not _home.owner_path_safe(root / "inbox", anchor):
            raise AttachmentError(error)
        resolved = _home.resolve_directory(root)
        if any(_home.is_under(resolved, _home.resolve_directory(checkout), allow_equal=True) for checkout in (repo, worktree)):
            raise AttachmentError(error)
    except (OSError, ValueError):
        raise AttachmentError(error) from None
    return root


def inbox_path(home: Path, repo: Path, worktree: Path, name: object) -> Path:
    inbox = _checked_root(home, repo, worktree, name, _DELIVERY_FAILED) / "inbox"
    try:
        if not inbox.is_dir():
            raise AttachmentError(_DELIVERY_FAILED)
    except OSError:
        raise AttachmentError(_DELIVERY_FAILED) from None
    return inbox


def remove(home: Path, repo: Path, worktree: Path, name: object) -> None:
    root = _checked_root(home, repo, worktree, name, _CLEANUP_FAILED)
    inbox = root / "inbox"
    try:
        if not root.exists():
            return
        if any(entry != inbox for entry in root.iterdir()):
            raise AttachmentError(_CLEANUP_FAILED)
        if inbox.exists():
            entries = list(inbox.iterdir())
            for entry in entries:
                if _home.is_reparse(entry) or not _regular(entry.lstat()):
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
def stage(home: Path, repo: Path, worktree: Path, sources: list[Path]) -> Iterator[dict[str, str]]:
    fingerprint = identity(sources)
    if fingerprint is None:
        yield {}
        return
    name = f"attachments-{uuid4().hex}"
    root = _checked_root(home, repo, worktree, name, _PREPARE_FAILED)
    try:
        # Earlier Windows Python versions ignore the owner-private directory mode.
        if os.name == "nt" and sys.version_info < (3, 12, 4):
            raise AttachmentError(_PREPARE_FAILED)
        root.mkdir(mode=0o700)
    except OSError:
        raise AttachmentError(_PREPARE_FAILED) from None
    try:
        metadata = _populate(root / "inbox", sources)
        yield {"attachment_identity": fingerprint, "attachment_directory": name, **metadata}
    except BaseException:
        with suppress(AttachmentError):
            remove(home, repo, worktree, name)
        raise


def _populate(inbox: Path, sources: list[Path]) -> dict[str, str]:
    total = 0
    seen: set[str] = set()
    try:
        inbox.mkdir()
        print("Copying attachments...", file=sys.stderr, flush=True)
        progress_at = time.monotonic() + _PROGRESS_SECONDS
        for position, source in enumerate(sources, 1):
            if not source.is_absolute():
                raise AttachmentError(f"Attachment {position} must be a readable regular file at an absolute path without links.")
            if not _portable_path(source):
                raise AttachmentError(f"Attachment {position} needs a portable file name and path.")
            name = source.name.lower()
            if name in seen:
                raise AttachmentError(f"Attachment {position} repeats an inbox file name.")
            seen.add(name)
            size, progress_at = _copy(source, inbox / source.name, position, progress_at)
            total += size
        if os.name != "nt":
            inbox.chmod(0o555)
    except OSError:
        raise AttachmentError(_PREPARE_FAILED) from None
    if total > WARNING_BYTES:
        return {"attachment_warning": f"Warning: attachments exceed {WARNING_BYTES:,} bytes in total."}
    return {}
