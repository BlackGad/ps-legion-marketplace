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
    at_home: bool = False

    @property
    def private(self) -> bool:
        inner = self.main / ".legion/.git"
        return owner_path_safe(inner, self.main) and inner.exists()

    @property
    def sealed(self) -> bool:
        folder = self.main / ".legion"
        return not self.at_home and owner_path_safe(folder, self.main) and folder.is_dir()

    @property
    def key(self) -> str:
        return os.path.normcase(str(self.worktree))


def existing_folder(path: Path) -> Path:
    folder = resolve_directory(path)
    if not folder.is_dir():
        raise ValueError(f"Context path must be an existing folder: {folder}")
    return folder


def find_place(path: Path, home: Path) -> Place:
    folder = existing_folder(path)
    home = resolve_directory(home)
    if same_path(folder, home):
        return Place(folder, folder, at_home=True)
    if git := shutil.which("git"):
        result = run_command(git, ["-C", str(folder), "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir"], timeout=5)
        if not result.exit_code:
            root, common = map(resolve_directory, map(Path, result.output.splitlines()))
            if root.name == ".legion":
                return find_place(root.parent, home)
            main = common.parent if common.name == ".git" else root
            if not same_path(main, home) and not same_path(root, home):
                return Place(main, root)
    for candidate in (folder, *folder.parents):
        if same_path(candidate, home):
            break
        seal = candidate / ".legion"
        if owner_path_safe(seal, candidate) and seal.is_dir():
            return Place(candidate, candidate)
    return Place(folder, folder)


def repository_root(path: Path, home: Path) -> Path:
    # The repository a folder belongs to, as Post addresses it.
    place = find_place(path, home)
    if place.at_home or not (place.sealed or (place.main / ".git").exists()):
        raise ValueError("Post needs a repository")
    return place.main
