from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes, retry_busy
from legion.core._home import owner_path_safe, repo_key, repositories_folder

_FILE = "path.txt"


class ProjectList:
    # One small file for each project that a Guardian has read. It is best effort: a failed write leaves the project out.
    def __init__(self, home: Path) -> None:
        self.home = home

    def add(self, project: Path) -> None:
        path = repositories_folder(self.home) / repo_key(project) / _FILE
        with suppress(OSError, ValueError):
            if owner_path_safe(path, self.home) and self._read(path) != project:
                retry_busy(lambda: atomic_write_bytes(path, str(project).encode(), keep_mode=False))

    def paths(self, warn: Callable[[str], None]) -> list[Path]:
        found = []
        for path in sorted(repositories_folder(self.home).glob(f"*/{_FILE}")):
            try:
                if not owner_path_safe(path, self.home):
                    raise ValueError
                project = self._read(path)
            except (OSError, ValueError):
                warn(f"The list of projects has an unreadable file; remove {path}")
                continue
            if project is not None and project.is_absolute():
                found.append(project)
        return found

    @staticmethod
    def _read(path: Path) -> Path | None:
        try:
            return Path(retry_busy(lambda: path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
