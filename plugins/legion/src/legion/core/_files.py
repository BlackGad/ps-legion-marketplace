# How Legion reads, writes, deletes and moves files. A failure is the real OSError with its path.
import os
import stat
import tempfile
from collections.abc import Callable
from io import BufferedReader, FileIO
from pathlib import Path
from time import sleep
from typing import IO, Optional


class FileChangedError(OSError):
    pass


# Windows lets another program, such as a virus scanner, hold a file for a moment. Waits about one second, short steps first.
# Public only for an operation that must repeat together with its own check; `before` runs ahead of each try.
def when_free[T](operation: Callable[[], T], *, before: Callable[[], None] | None = None) -> T:
    for delay in (0.025, 0.05, 0.1, 0.2, 0.3, 0.325):
        if before is not None:
            before()
        try:
            return operation()
        except PermissionError:
            sleep(delay)  # wait-ok: a short retry for transient Windows file sharing
    if before is not None:
        before()
    return operation()


# `raw` opens without a buffer.
def open_read(path: Path, *, raw: bool = False) -> BufferedReader | FileIO:
    if raw:
        return when_free(lambda: path.open("rb", buffering=0))
    return when_free(lambda: path.open("rb"))


def read_bytes(path: Path) -> bytes:
    return when_free(path.read_bytes)


def read_text(path: Path, *, errors: str = "strict") -> str:
    return when_free(lambda: path.read_text(encoding="utf-8-sig", errors=errors))


def delete_file(path: Path, *, missing_ok: bool = False) -> None:
    when_free(lambda: path.unlink(missing_ok=missing_ok))


def delete_folder(path: Path) -> None:
    when_free(path.rmdir)


def move(source: Path, destination: Path) -> Path:
    return when_free(lambda: source.rename(destination))


def write_text(path: Path, text: str, *, keep_mode: bool = True, add_mode: int = 0) -> None:
    write_bytes(path, text.encode("utf-8"), keep_mode=keep_mode, add_mode=add_mode)


def write_bytes(path: Path, data: bytes, *, keep_mode: bool = True, add_mode: int = 0, verify: Optional[Callable[[], bool]] = None) -> None:
    write_stream(path, lambda stream: stream.write(data), keep_mode=keep_mode, add_mode=add_mode, verify=verify)


# Stages the whole file, then replaces in one step. verify runs after staging and before each replace; False keeps the current file.
# Only a failed replace step has `filename2`, so a caller can tell it from a failed staging.
def write_stream(path: Path, write: Callable[[IO[bytes]], object], *, keep_mode: bool = True, add_mode: int = 0, verify: Optional[Callable[[], bool]] = None) -> None:
    temp: Optional[Path] = None
    copied_read_only = False

    def check_before_replace() -> None:
        if verify is not None and not verify():
            raise FileChangedError(f"{path} changed while it was being written")

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        if keep_mode and path.is_file():
            mode = path.stat().st_mode | add_mode
            temp.chmod(mode)
            copied_read_only = not mode & stat.S_IWRITE
        elif add_mode:
            temp.chmod(temp.stat().st_mode | add_mode)
        when_free(lambda: temp.replace(path), before=check_before_replace)
    except BaseException as failure:
        if temp is not None:
            try:
                # Windows refuses to unlink a temporary file with the copied read-only mode.
                if os.name == "nt" and copied_read_only:
                    temp.chmod(stat.S_IWRITE)
                temp.unlink(missing_ok=True)
            except OSError as error:
                failure.add_note(f"cleanup failed: {' '.join(str(error).split())}")
        raise
