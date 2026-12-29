import os
import stat
from collections.abc import Collection
from contextlib import suppress
from pathlib import Path

from legion.core._atomic_write import retry_busy
from legion.core._home import is_reparse_stat, unlink_readonly
from legion.core._regular_file import NotRegularFileError


class FolderEntryBusyError(OSError):
    def __init__(self, entry: str) -> None:
        self.entry = entry
        super().__init__(f"Close {entry} and try deleting again.")


def _delete_entry(root: Path, path: Path, *, plain: bool = False) -> None:
    def remove() -> None:
        info = path.lstat()
        if plain and (is_reparse_stat(info) or not stat.S_ISREG(info.st_mode)):
            raise NotRegularFileError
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
            return FolderEntryBusyError(path.name)
        return error

    with suppress(FileNotFoundError):
        retry_busy(remove, failure)


def clear_folder(folder: Path, *, last: str, files: Collection[str] | None = None) -> bool:
    # A caller that has checked a flat folder can limit the deletion to those names.
    if files is not None:
        for name in files:
            if name != last:
                _delete_entry(folder, folder / name, plain=True)
        if last in files:
            _delete_entry(folder, folder / last, plain=True)
        return bool(files)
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
