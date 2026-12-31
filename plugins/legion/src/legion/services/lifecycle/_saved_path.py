# The PATH that lifecycle commands run with.

import os
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from legion.core._home import owner_path_safe, path_contains
from legion.services.installation import _tool_install, _user_path


@contextmanager
def saved_path(*first: Path, worker_home: Path | None = None) -> Iterator[None]:
    before = os.environ.get("PATH")
    try:
        if worker_home is not None and sys.platform == "win32":
            for tool in _tool_install.load_tools():
                windows = tool.install.windows
                if windows is None or windows.download.zip.kind != "zip":
                    continue
                root = worker_home / ".legion" / "tools" / tool.id
                program = _tool_install.portable_command(tool.install, root)
                if program is not None and program.is_file() and owner_path_safe(program, worker_home):
                    first = (program.parent, *first)
        if first:
            os.environ["PATH"] = os.pathsep.join([*(str(folder) for folder in first), *filter(None, (before or "").split(os.pathsep))])
        add_saved_folders()
        yield
    finally:
        if before is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = before


def add_saved_folders() -> None:
    if sys.platform == "win32":
        path = os.environ.get("PATH", "")
        for folder in _user_path.persistent_folders():
            if not path_contains(path, Path(folder)):
                path = os.pathsep.join(filter(None, (path, folder)))
        os.environ["PATH"] = path
