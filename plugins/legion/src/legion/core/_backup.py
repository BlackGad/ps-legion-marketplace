import os
import shutil
import sys
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from legion.core._home import owner_path_safe

if sys.platform == "win32":
    import ctypes


def backup_path(home: Path, name: str) -> Path:
    if Path(name).name != name or name in ("", ".", ".."):
        raise ValueError("A backup needs a file name.")
    folder = home / ".legion" / "backup"
    if not owner_path_safe(folder, home):
        raise OSError("The backup folder is linked.")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not owner_path_safe(folder, home):
        raise OSError("The backup folder is linked.")
    if os.name != "nt" and folder.stat().st_mode & 0o077:
        raise PermissionError("The backup folder needs private permissions.")
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S.%fZ")
    path = folder / f"{stamp}-{name}"
    suffix = 1
    while os.path.lexists(path):
        path = folder / f"{stamp}-{suffix}-{name}"
        suffix += 1
    return path


def copy_for_backup(home: Path, source: Path, original: bytes) -> None:
    destination = backup_path(home, source.name)
    descriptor = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            if sys.platform == "win32":
                _copy_access(source, destination)
            stream.write(original)
            stream.flush()
            os.fsync(stream.fileno())
        shutil.copymode(source, destination)
    except BaseException:
        with suppress(OSError):
            destination.unlink()
        raise


if sys.platform == "win32":

    def _copy_access(source: Path, destination: Path) -> None:
        security = ctypes.WinDLL("advapi32")
        descriptor = ctypes.c_void_p()
        acl = ctypes.c_void_p()
        file_object = 1
        dacl_information = 4
        protected_dacl = 0x80000000
        error = security.GetNamedSecurityInfoW(str(source), file_object, dacl_information, None, None, ctypes.byref(acl), None, ctypes.byref(descriptor))
        if error:
            raise ctypes.WinError(error)
        try:
            error = security.SetNamedSecurityInfoW(str(destination), file_object, ctypes.c_uint32(dacl_information | protected_dacl), None, None, acl, None)
            if error:
                raise ctypes.WinError(error)
        finally:
            ctypes.windll.kernel32.LocalFree(descriptor)
