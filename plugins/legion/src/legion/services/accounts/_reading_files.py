from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe, same_path


def reading_path(home: Path, account: str) -> Path:
    return home / ".legion" / "temp" / "limits" / f"{account}.json"


# Move or remove a reading while the caller holds the settings lock.
@contextmanager
def change_account_reading(home: Path, account: str, new_id: str | None = None) -> Iterator[None]:
    source = reading_path(home, account)
    target = reading_path(home, new_id) if new_id is not None else None
    if not owner_path_safe(source, home) or (target is not None and not owner_path_safe(target, home)):
        raise OSError("the account's limits cache path is unsafe")
    if target is not None and same_path(source, target):
        yield
        return

    saved = source.read_bytes() if source.exists() else None
    if target is not None:
        if saved is None:
            target.unlink(missing_ok=True)
        else:
            atomic_write_bytes(target, saved, keep_mode=False)
    try:
        source.unlink(missing_ok=True)
        yield
    except BaseException:
        if saved is not None:
            atomic_write_bytes(source, saved, keep_mode=False)
        if target is not None:
            target.unlink(missing_ok=True)
        raise
