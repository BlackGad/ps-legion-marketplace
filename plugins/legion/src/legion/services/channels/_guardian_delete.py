import os
import shutil
import stat
from contextlib import suppress
from functools import partial
from pathlib import Path

from legion.core import _settings_io
from legion.core._guardian_store import retire_guardian
from legion.core._home import (
    check_guardian_id,
    is_reparse_stat,
    owner_path_safe,
    unlink_readonly,
)
from legion.core._session_store import list_sessions, sessions_folder
from legion.services.channels import _channel


def guardian_channel_links(home: Path, guardian: str) -> list[str]:
    check_guardian_id(guardian)
    settings = _settings_io.load_or_empty(home, references=False)
    return [channel.id for channel in settings.channels if channel.guardian == guardian]


def delete_guardian(home: Path, guardian: str) -> str:
    retired = retire_guardian(home, guardian)
    if retired is None:
        return f"skip: Guardian {guardian} (already done)"
    links = guardian_channel_links(home, guardian)
    for link in links:
        _channel.remove(home, link, guardian=guardian)

    warnings: list[str] = []
    sessions = [session for session in list_sessions(home, warnings.append) if session.guardian == guardian]
    if warnings:
        raise ValueError(f"Could not finish deleting Guardian {guardian}. {warnings[0]}")
    for session in sessions:
        folder = sessions_folder(home) / session.id
        # Keep the record identifying the Guardian until the rest has been removed.
        _clear_folder(home, folder, record="session.json")
    removed = _clear_folder(home, retired)
    if not links and not sessions and not removed:
        return f"skip: Guardian {guardian} (already done)"
    return f"deleted: Guardian {guardian}"


def _clear_folder(home: Path, folder: Path, *, record: str = "") -> bool:
    if not owner_path_safe(folder, home):
        raise ValueError(f"{folder.name} needs a regular folder without links.")
    paths = sorted(folder.iterdir(), key=lambda path: path.name == record)
    for path in paths:
        with suppress(FileNotFoundError):
            info = path.lstat()
            if path.is_junction():
                path.rmdir()
            elif stat.S_ISDIR(info.st_mode) and not is_reparse_stat(info):
                shutil.rmtree(path, onexc=partial(unlink_readonly, folder))
            else:
                try:
                    path.unlink()
                except PermissionError as error:
                    unlink_readonly(folder, os.unlink, str(path), error)
    return bool(paths)
