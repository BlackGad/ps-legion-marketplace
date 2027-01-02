# How Legion reads, writes, deletes and moves files. A failure is the real OSError with its path.
import ctypes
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


# Windows lets another program, such as a virus scanner, hold a file for a moment: wait about one second, short steps first.
# Linux and macOS have no such holder, so a refusal there is lasting.
# Public only for an operation that must repeat together with its own check; `before` runs ahead of each try.
def when_free[T](operation: Callable[[], T], *, before: Callable[[], None] | None = None) -> T:
    delays = iter((0.025, 0.05, 0.1, 0.2, 0.3, 0.325))
    while True:
        if before is not None:
            before()
        try:
            return operation()
        except PermissionError:
            delay = next(delays, None)
            if delay is None or os.name != "nt":
                raise
            sleep(delay)  # wait-ok: a short retry for transient Windows file sharing


# A `verify` for a change that follows a read: the file still holds `original`, or is still absent when that is None.
def unchanged(path: Path, original: bytes | None) -> Callable[[], bool]:
    if original is None:
        return lambda: not os.path.lexists(path)
    return lambda: path.is_file() and read_bytes(path) == original


def _check(path: Path, verify: Optional[Callable[[], bool]]) -> None:
    if verify is not None and not verify():
        raise FileChangedError(f"{path} changed while it was being written")


# `raw` opens without a buffer.
def open_read(path: Path, *, raw: bool = False) -> BufferedReader | FileIO:
    if raw:
        return when_free(lambda: path.open("rb", buffering=0))
    return when_free(lambda: path.open("rb"))


def read_bytes(path: Path) -> bytes:
    return when_free(path.read_bytes)


def read_if_present(path: Path) -> bytes | None:
    try:
        return read_bytes(path)
    except FileNotFoundError:
        return None


def read_text(path: Path, *, errors: str = "strict") -> str:
    return when_free(lambda: path.read_text(encoding="utf-8-sig", errors=errors))


# verify runs before each try; False keeps the file.
def delete_file(path: Path, *, missing_ok: bool = False, verify: Optional[Callable[[], bool]] = None) -> None:
    when_free(lambda: path.unlink(missing_ok=missing_ok), before=lambda: _check(path, verify))


def delete_folder(path: Path) -> None:
    when_free(path.rmdir)


def move(source: Path, destination: Path, *, write_through: bool = False) -> Path:
    if os.name == "nt" and write_through:
        move_file = ctypes.WinDLL("kernel32", use_last_error=True).MoveFileExW
        move_file.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32]
        move_file.restype = ctypes.c_int

        def move_on_disk() -> Path:
            if not move_file(str(source), str(destination), 0x8):  # MOVEFILE_WRITE_THROUGH
                raise ctypes.WinError(ctypes.get_last_error())
            return destination

        return when_free(move_on_disk)
    return when_free(lambda: source.rename(destination))


def write_text(path: Path, text: str) -> None:
    write_bytes(path, text.encode("utf-8"))


def write_bytes(path: Path, data: bytes, *, keep_mode: bool = True, new_mode: int = 0, verify: Optional[Callable[[], bool]] = None) -> None:
    write_stream(path, lambda stream: stream.write(data), keep_mode=keep_mode, new_mode=new_mode, verify=verify)


# Stages the whole file, then replaces in one step. verify runs after staging and before each replace; False keeps the current file.
# `new_mode` adds permission bits to a file that did not exist; an existing file is never widened.
# Only a failed replace step has `filename2`, so a caller can tell it from a failed staging.
def write_stream(path: Path, write: Callable[[IO[bytes]], object], *, keep_mode: bool = True, new_mode: int = 0, verify: Optional[Callable[[], bool]] = None) -> None:
    temp: Optional[Path] = None
    copied_read_only = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
            write(stream)
            stream.flush()
            os.fsync(stream.fileno())
        if keep_mode and path.is_file():
            mode = path.stat().st_mode
            temp.chmod(mode)
            copied_read_only = not mode & stat.S_IWRITE
        elif new_mode and not path.exists():
            temp.chmod(temp.stat().st_mode | new_mode)
        when_free(lambda: temp.replace(path), before=lambda: _check(path, verify))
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
