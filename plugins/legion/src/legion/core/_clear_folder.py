import os
import stat
from contextlib import suppress
from pathlib import Path

from legion.core._atomic_write import retry_busy
from legion.core._home import is_reparse_stat, unlink_readonly


class FolderEntryBusyError(OSError):
    pass


def _delete_entry(root: Path, path: Path) -> None:
    def remove() -> None:
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            if not is_reparse_stat(info):
                for child in path.iterdir():
                    _delete_entry(root, child)
            remove_path = path.rmdir
            remove_readonly = os.rmdir
        else:
            remove_path = path.unlink
            remove_readonly = os.unlink
        try:
            remove_path()
        except PermissionError as error:
            if os.name != "nt" or not info.st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
                raise
            unlink_readonly(root, remove_readonly, str(path), error)

    def failure(error: OSError) -> OSError:
        if isinstance(error, PermissionError):
            return FolderEntryBusyError(f"Close {path.name} and try deleting again.")
        return error

    with suppress(FileNotFoundError):
        retry_busy(remove, failure)


def clear_folder(folder: Path, *, last: str) -> bool:
    try:
        entries = list(folder.iterdir())
    except FileNotFoundError:
        return False
    last_path = folder / last
    for path in entries:
        if path != last_path:
            _delete_entry(folder, path)
    _delete_entry(folder, last_path)
    return bool(entries)
