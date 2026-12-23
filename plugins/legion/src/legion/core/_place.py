import os
import shutil
from dataclasses import dataclass
from pathlib import Path

from legion.core._home import owner_path_safe, resolve_directory, same_path
from legion.core._run import run_command


@dataclass(frozen=True)
class Place:
    main: Path
    worktree: Path

    @property
    def private(self) -> bool:
        inner = self.main / ".legion/.git"
        return owner_path_safe(inner, self.main) and inner.exists()

    @property
    def sealed(self) -> bool:
        folder = self.main / ".legion"
        return owner_path_safe(folder, self.main) and folder.is_dir()

    @property
    def key(self) -> str:
        return os.path.normcase(str(self.worktree))


def find_place(path: Path, home: Path) -> Place:
    folder = resolve_directory(path)
    if not folder.is_dir():
        raise ValueError(f"Context path must be an existing folder: {folder}")
    if git := shutil.which("git"):
        result = run_command(git, ["-C", str(folder), "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"], timeout=5)
        if not result.exit_code:
            root, common = map(resolve_directory, map(Path, result.output.splitlines()))
            if root.name == ".legion":
                return find_place(root.parent, home)
            main = common.parent if common.name == ".git" else root
            return Place(main, root)
    for candidate in (folder, *folder.parents):
        seal = candidate / ".legion"
        if not same_path(candidate, resolve_directory(home)) and owner_path_safe(seal, candidate) and seal.is_dir():
            return Place(candidate, candidate)
    return Place(folder, folder)
