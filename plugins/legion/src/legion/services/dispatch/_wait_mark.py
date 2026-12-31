# The file a running `legion wait` keeps fresh, so the reminder knows somebody waits. It is not a lock.
import hashlib
import stat
import time
from contextlib import suppress
from pathlib import Path
from typing import Self

from legion.core import _files
from legion.core import _home

# A wait touches its file every second. The margin covers a slow journal read on a busy computer.
FRESH_SECONDS = 15.0


class WaitMark:
    def __init__(self, home: Path, id: str) -> None:
        self._home = home
        self._path = _home.run_folder(home) / f"wait-{hashlib.sha256(id.encode()).hexdigest()}"
        self._touched = False

    def __enter__(self) -> Self:
        return self

    # A poll that never touched leaves the file of another wait alone.
    def __exit__(self, *_: object) -> None:
        if self._touched:
            self.remove()

    def touch(self) -> None:
        with suppress(OSError):
            if _home.owner_path_safe(self._path, self._home):
                self._path.parent.mkdir(parents=True, exist_ok=True)
                self._path.touch()
                self._touched = True

    def fresh(self) -> bool:
        try:
            if not _home.owner_path_safe(self._path, self._home):
                return False
            found = self._path.stat()
            # The distance either way, so a clock set back cannot keep an old file fresh.
            return stat.S_ISREG(found.st_mode) and abs(time.time() - found.st_mtime) < FRESH_SECONDS
        except OSError:
            return False

    def remove(self) -> None:
        with suppress(OSError):
            if _home.owner_path_safe(self._path, self._home):
                _files.delete_file(self._path)
