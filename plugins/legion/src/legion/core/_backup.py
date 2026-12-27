from datetime import UTC, datetime
from os.path import lexists
from pathlib import Path
from uuid import uuid4

from legion.core._home import link_refusal, owner_path_safe


def move_to_backup(home: Path, path: Path) -> Path:
    backup = home / ".legion" / "backup"
    for candidate in (path, backup):
        if not owner_path_safe(candidate, home):
            raise OSError(link_refusal(candidate))
    backup.mkdir(mode=0o700, parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    while True:
        destination = backup / f"{timestamp}-{uuid4().hex}-{path.name}"
        if not lexists(destination):
            return path.rename(destination)
