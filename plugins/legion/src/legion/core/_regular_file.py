import os
import stat
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from functools import partial
from pathlib import Path
from typing import IO

from legion.core._attachment_inbox import windows_device_name
from legion.core._atomic_write import retry_busy
from legion.core._home import is_reparse, owner_path_safe


class NotRegularFileError(ValueError):
    pass


def plain_local_path(source: Path) -> bool:
    if not source.is_absolute() or source.anchor.startswith(("//", "\\\\")):
        return False
    for part in source.parts[1:]:
        if part == ".." or any(char in part for char in (":", "\\", "\0")):
            return False
        if os.name == "nt" and (part.endswith((".", " ")) or windows_device_name(part)):
            return False
    return True


def _regular(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _open_readonly(name: str, flags: int) -> int:
    return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))


@contextmanager
def open_regular(source: Path, *, stop_root: Path | None = None) -> Iterator[tuple[IO[bytes], int]]:
    with ExitStack() as handles:
        try:
            root = Path(source.anchor) if stop_root is None else stop_root
            if (stop_root is None and is_reparse(root)) or not owner_path_safe(source, root):
                raise NotRegularFileError
            original = source.lstat()
            if not _regular(original):
                raise NotRegularFileError
            read = partial(open, source, "rb", buffering=0, opener=_open_readonly)
            incoming = handles.enter_context(retry_busy(read) if stop_root is not None else read())
            opened = os.fstat(incoming.fileno())
            if not _regular(opened) or not os.path.samestat(original, opened):
                raise NotRegularFileError
        except (OSError, ValueError):
            raise NotRegularFileError from None
        yield incoming, opened.st_size
