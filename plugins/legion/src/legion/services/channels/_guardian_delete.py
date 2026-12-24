import os
import shutil
import stat
from contextlib import suppress
from functools import partial
from pathlib import Path

from legion.core import _settings_io
from legion.core._atomic_write import retry_busy
from legion.core._home import (
    check_guardian_id,
    guardians_folder,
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
    check_guardian_id(guardian)
    folder = guardians_folder(home) / guardian
    if not owner_path_safe(folder, home) or (folder.exists() and not folder.is_dir()):
        raise ValueError(f"Guardian {guardian} needs a regular folder without links.")
    if not folder.is_dir():
        return f"skip: Guardian {guardian} (already done)"
    links = guardian_channel_links(home, guardian)
    for link in links:
        _channel.remove(home, link, guardian=guardian)

    sessions = [session for session in list_sessions(home, lambda _: None) if session.guardian == guardian]
    for session in sessions:
        _clear_folder(home, sessions_folder(home) / session.id, record="session.json")
    removed = _clear_folder(home, folder, record="profile.md")
    if not links and not sessions and not removed:
        return f"skip: Guardian {guardian} (already done)"
    return f"deleted: Guardian {guardian}"


def _clear_folder(home: Path, folder: Path, *, record: str) -> bool:
    if not owner_path_safe(folder, home):
        raise ValueError(f"{folder.name} needs a regular folder without links.")
    # Leave the record in place until the rest is gone so a repeat can find it.
    paths = sorted(folder.iterdir(), key=lambda path: path.name == record)
    for path in paths:
        with suppress(FileNotFoundError):
            retry_busy(partial(_remove, folder, path), partial(_remove_error, path))
    return bool(paths)


def _remove(folder: Path, path: Path) -> None:
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode) and not is_reparse_stat(info):
        shutil.rmtree(path, onexc=partial(unlink_readonly, folder))
    else:
        try:
            path.unlink()
        except PermissionError as error:
            unlink_readonly(folder, os.unlink, str(path), error)


def _remove_error(path: Path, error: OSError) -> Exception:
    if isinstance(error, PermissionError):
        return ValueError(f"Close {Path(error.filename).name if error.filename else path.name} and try deleting again.")
    return error
