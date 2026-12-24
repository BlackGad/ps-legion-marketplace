import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal, get_args

from filelock import FileLock, Timeout

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import (
    footprint_index,
    full_path,
    home_path,
    is_under,
    owner_path_safe,
    same_path,
)
from legion.core._settings_models import (
    SchemaVersion,
    SettingsModel,
    Text,
)

FootprintKind = Literal["file", "folder", "path-entry"]


class Footprint(SettingsModel):
    kind: FootprintKind
    path: Text
    key: str = ""
    value: str = ""
    owners: list[str]


class FootprintIndex(SettingsModel):
    schema_version: SchemaVersion
    entries: list[Footprint]


class FootprintError(Exception):
    pass


@contextmanager
def lock(home: Path) -> Iterator[None]:
    index = footprint_index(home)
    if not owner_path_safe(index, home):
        raise FootprintError("Footprint index contains a link; resolve it before writing")
    index.parent.mkdir(parents=True, exist_ok=True)
    file_lock = FileLock(str(index) + ".lock", timeout=30)
    try:
        try:
            file_lock.acquire()
        except FileNotFoundError:
            # The legion folder can be deleted while a writer waits.
            if not owner_path_safe(index, home):
                raise FootprintError("Footprint index contains a link; resolve it before writing") from None
            index.parent.mkdir(parents=True, exist_ok=True)
            file_lock.acquire()
    except Timeout:
        raise FootprintError("Footprint index is busy; another legion command is still running") from None
    try:
        yield
    finally:
        file_lock.release()


def read(home: Path) -> FootprintIndex:
    index = footprint_index(home)
    if not index.exists():
        return FootprintIndex.model_validate({"schemaVersion": 1, "entries": []})
    data = json.loads(index.read_text(encoding="utf-8-sig"))
    # An index of the previous release can hold kinds that are retired now; keep the supported records.
    data["entries"] = [entry for entry in data.get("entries", []) if entry.get("kind") in get_args(FootprintKind)]
    return FootprintIndex.model_validate(data)


def _write(home: Path, data: FootprintIndex) -> None:
    index = footprint_index(home)
    atomic_write_bytes(index, (data.model_dump_json(by_alias=True, indent=2) + "\n").encode("utf-8"), keep_mode=False)


def stored_path(home: Path, path: Path | str) -> str:
    if str(path) == "user PATH":
        return "user PATH"
    full = full_path(home_path(str(path), home))
    if is_under(full, home):
        return "~/" + full.relative_to(full_path(home)).as_posix()
    return str(full)


def add(home: Path, kind: FootprintKind, path: Path | str, owner: str, key: str = "", value: str = "") -> None:
    stored = stored_path(home, path)
    with lock(home):
        data = read(home)
        for entry in data.entries:
            if entry.kind == kind and same_path(Path(entry.path), Path(stored)) and entry.key == key and entry.value == value:
                if owner not in entry.owners:
                    entry.owners.append(owner)
                    _write(home, data)
                return
        data.entries.append(Footprint(kind=kind, path=stored, key=key, value=value, owners=[owner]))
        _write(home, data)


def remove_exact(home: Path, kind: FootprintKind, path: Path | str, key: str, value: str) -> None:
    target = full_path(home_path(str(path), home))
    with lock(home):
        data = read(home)
        kept = [entry for entry in data.entries if entry.kind != kind or not same_path(full_path(home_path(entry.path, home)), target) or entry.key != key or entry.value != value]
        if len(kept) != len(data.entries):
            _write(home, data.model_copy(update={"entries": kept}))
