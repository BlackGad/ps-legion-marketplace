import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from time import sleep
from typing import IO, Optional


class AtomicWriteError(OSError):
    def __init__(self, failure: OSError, *, replacing: bool, cleanup_failure: Optional[OSError]) -> None:
        super().__init__(str(failure))
        self.failure = failure
        self.replacing = replacing
        self.cleanup_failure = cleanup_failure


class FileChangedError(OSError):
    cleanup_failure: OSError | None = None


def retry_busy[T](operation: Callable[[], T], error: Callable[[OSError], Exception] = lambda failure: failure, *, before: Callable[[], None] | None = None) -> T:
    # A Windows reader can briefly prevent a file from being read, replaced or removed.
    for delay in (0.025, 0.05, 0.1, 0.2, 0.3, 0.325, 0):
        if before is not None:
            before()
        try:
            return operation()
        except OSError as failure:
            if not isinstance(failure, PermissionError) or not delay:
                raise error(failure) from None
            sleep(delay)  # wait-ok: a short retry for transient Windows file sharing
    raise AssertionError("file retry exhausted")


# verify runs after staging and just before each replace attempt. False keeps the current file.
def atomic_write_bytes(path: Path, data: bytes, *, keep_mode: bool = True, add_mode: int = 0, verify: Optional[Callable[[], bool]] = None) -> None:
    atomic_write(path, lambda stream: stream.write(data), keep_mode=keep_mode, add_mode=add_mode, verify=verify)


def atomic_write(path: Path, write: Callable[[IO[bytes]], object], *, keep_mode: bool = True, add_mode: int = 0, verify: Optional[Callable[[], bool]] = None) -> None:
    temp: Optional[Path] = None
    copied_read_only = False
    replacing = False

    def check_before_replace() -> None:
        nonlocal replacing
        replacing = False
        if verify is not None and not verify():
            raise FileChangedError(f"{path} changed while it was being written")
        replacing = True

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
        retry_busy(lambda: temp.replace(path), before=check_before_replace)
    except BaseException as failure:
        cleanup_failure: Optional[OSError] = None
        if temp is not None:
            try:
                # Windows refuses to unlink a temporary file with the copied read-only mode.
                if os.name == "nt" and copied_read_only:
                    temp.chmod(stat.S_IWRITE)
                temp.unlink(missing_ok=True)
            except OSError as error:
                cleanup_failure = error
        if isinstance(failure, FileChangedError):
            failure.cleanup_failure = cleanup_failure
        elif isinstance(failure, OSError):
            raise AtomicWriteError(failure, replacing=replacing, cleanup_failure=cleanup_failure) from failure
        raise
