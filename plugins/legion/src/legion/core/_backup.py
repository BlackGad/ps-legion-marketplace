from datetime import UTC, datetime
from os.path import lexists
from pathlib import Path

from legion.core import _files
from legion.core._home import link_refusal, owner_path_safe


def backup_folder(home: Path) -> Path:
    backup = home / ".legion" / "backup"
    if not owner_path_safe(backup, home):
        raise OSError(link_refusal(backup))
    backup.mkdir(mode=0o700, parents=True, exist_ok=True)
    return backup


def backup_path(home: Path, name: str) -> Path:
    if name in {"", ".", ".."} or Path(name).name != name:
        raise ValueError("A backup needs a file or folder name.")
    backup = backup_folder(home)
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    destination = backup / f"{timestamp}-{name}"
    suffix = 0
    while lexists(destination):
        suffix += 1
        destination = backup / f"{timestamp}-{suffix}-{name}"
    return destination


def move_to_backup(home: Path, path: Path) -> Path:
    def move() -> Path:
        if not owner_path_safe(path, home):
            raise OSError(link_refusal(path))
        return path.rename(backup_path(home, path.name))  # file-ok: the link check repeats with the move

    return _files.when_free(move)
