from collections.abc import Callable, Iterator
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
        with suppress(OSError, ValueError):
            path = repositories_folder(self.home) / repo_key(project) / _FILE
            if owner_path_safe(path, self.home) and self._read(path) != project:
                retry_busy(lambda: atomic_write_bytes(path, str(project).encode(), keep_mode=False))

    def paths(self, warn: Callable[[str | None, str], None]) -> Iterator[Path]:
        root = repositories_folder(self.home)
        if not owner_path_safe(root, self.home):
            warn(None, f"{root.relative_to(self.home).as_posix()} is or holds a link; look at it")
            return
        for folder in sorted(root.glob("*/")):
            entry = folder.relative_to(self.home).as_posix()
            if not owner_path_safe(folder / _FILE, self.home):
                warn(folder.name, f"{entry} is or holds a link; look at it")
                continue
            try:
                project = self._read(folder / _FILE)
                if project is not None and (not project.is_absolute() or repo_key(project) != folder.name):
                    raise ValueError
            except (OSError, ValueError):
                warn(folder.name, f"{entry} does not hold the path of its project; look at it")
                continue
            if project is not None:
                yield project

    @staticmethod
    def _read(path: Path) -> Path | None:
        try:
            return Path(retry_busy(lambda: path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
