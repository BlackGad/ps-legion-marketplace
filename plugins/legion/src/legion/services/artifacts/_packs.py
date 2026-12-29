import os
import re
import stat
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from io import BytesIO
from pathlib import Path
from typing import Annotated, IO

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
)

from legion.core._atomic_write import atomic_write, replace_path, retry_busy
from legion.core._attachment_inbox import windows_device_name
from legion.core._clear_folder import FolderEntryBusyError, clear_folder
from legion.core._home import (
    is_reparse_stat,
    owner_path_safe,
    resolve_directory,
)
from legion.core._regular_file import NotRegularFileError, open_regular, plain_local_path
from legion.core._strategy_models import TaskKey, TimestampId, Title
from legion.services.repository._guard import GuardBusyError, guard
from legion.services.strategy._places import new_id

_INDEX = "index.json"
_INDEX_LIMIT = 16 * 1024
_FILE_LIMIT = 100 * 1024**2
_UNFINISHED = re.compile(r"\..+\.[a-z0-9_]{8}\.tmp")
_ID = TypeAdapter(TimestampId)
_NO_PACK = "No pack has this ID. List the packs first."
_LINK = "The packs folder is a link. Use a real folder."
_DELETE_CONTENT = "This pack holds a folder or a link. Legion deletes only plain files. Look inside first."
_GONE = "This project or Guardian is no longer here. Nothing was changed."
_PLAIN_FILE = "This is not a plain file that Legion can read."
_PRIVATE_SOURCE = "This file is in Legion's own folder. Only files from your own Guardian folder or from temp can be added."
_LARGE_FILE = "This file is larger than 100 MiB. Keep it elsewhere and write in the pack where it is."
_BAD_NAME = 'This name cannot be used for a file. Use up to 100 characters without / \\ : * ? " < > |, without a dot or space at the start or end.'
_TAKEN = "The pack already has a file with this name. Replace that file or choose another name."
_GUARDIAN_WORK = "A Guardian's own pack belongs to no project, so it has no work item."
BUSY = "Another session is changing files here. Try again."
_INVALID_FIELDS = {
    "title": "Give the pack a title of 1 to 60 characters on one line.",
    "description": "Keep the description on one line, up to 200 characters. Put longer text in a file.",
    "tags": "A tag is one word of up to 30 letters, digits or hyphens. A pack has at most 10 tags.",
    "workItem": "Give the ID of a goal, milestone or backlog item, or a task as milestone ID/number.",
}


class _Index(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, serialize_by_alias=True)

    title: Title
    description: Annotated[str, Field(max_length=200, pattern=r"^[^\r\n]*$")] | None = None
    work_item: TimestampId | TaskKey | None = Field(None, alias="workItem")
    tags: Annotated[list[Annotated[str, Field(pattern=r"^[\p{Ll}\p{Lo}\p{Lm}\p{Nd}-]{1,30}$")]], Field(max_length=10)] = Field(default_factory=list)
    pinned: bool = False


def _id_ok(identifier: str) -> bool:
    try:
        _ID.validate_python(identifier)
    except ValidationError:
        return False
    return True


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _busy(name: str) -> ValueError:
    return ValueError(f"{name} is open in another program. Close it and try again.")


def _write(target: Path, write: Callable[[IO[bytes]], object]) -> None:
    try:
        retry_busy(lambda: atomic_write(target, write))
    except PermissionError:
        raise _busy(target.name) from None


def _new_name(folder: Path, name: str, previous: Path | None = None) -> Path:
    target = folder / name
    if _key(name.rstrip(" .")) == _INDEX:
        raise ValueError("This name belongs to the pack itself. Choose another one.")
    if not (
        1 <= len(name) <= 100
        and not any(unicodedata.category(char) in {"Cc", "Cs"} for char in name)
        and len(name.encode()) <= 200
        and not name.startswith((".", " "))
        and not name.endswith((".", " "))
        and not any(char in name for char in '/\\:*?"<>|')
        and not windows_device_name(name)
    ):
        raise ValueError(_BAD_NAME)
    occupied = os.path.lexists(target)
    if occupied and target.samefile(folder / _INDEX):
        raise ValueError("This name belongs to the pack itself. Choose another one.")
    key = _key(name)
    previous_name = previous.name if previous is not None else None
    if any(entry.name != previous_name and _key(entry.name) == key for entry in folder.iterdir()):
        raise ValueError(_TAKEN)
    if occupied and (previous is None or not target.samefile(previous)):
        raise ValueError(_TAKEN)
    return target


def _entries(folder: Path) -> dict[str, int]:
    files = {}
    try:
        for entry in folder.iterdir():
            info = entry.lstat()
            entry.name.encode()
            if is_reparse_stat(info) or not stat.S_ISREG(info.st_mode):
                raise NotRegularFileError
            files[entry.name] = info.st_size
    except (OSError, UnicodeError, NotRegularFileError):
        raise NotRegularFileError(f"Pack {folder.name} holds something that is not a plain file with a readable name.") from None
    return files


class Packs:
    def __init__(self, folder: Path, boundary: Path, anchor: Path) -> None:
        self.folder = folder
        self.boundary = boundary
        self.anchor = anchor

    def _check_folder(self) -> None:
        if not owner_path_safe(self.folder, self.boundary):
            raise ValueError(_LINK)

    @contextmanager
    def _changing(self) -> Iterator[None]:
        def check_anchor() -> None:
            self._check_folder()
            exists = self.anchor.is_file() if self.anchor.name == "profile.md" else self.anchor.is_dir()
            if not exists or not owner_path_safe(self.anchor, self.boundary):
                raise ValueError(_GONE)

        check_anchor()
        try:
            with guard(self.boundary):
                check_anchor()
                yield
        except GuardBusyError:
            raise ValueError(BUSY) from None

    def ids(self) -> set[str]:
        if not owner_path_safe(self.folder, self.boundary) or not self.folder.is_dir():
            return set()
        return {entry.name for entry in self.folder.iterdir() if _id_ok(entry.name) and entry.is_dir()}

    def _path(self, identifier: str) -> Path:
        if not _id_ok(identifier):
            raise ValueError(_NO_PACK)
        path = self.folder / identifier
        if not owner_path_safe(path, self.boundary):
            raise ValueError(_LINK)
        if not path.is_dir():
            raise ValueError(_NO_PACK)
        return path

    def _index(self, folder: Path, *, changing: bool) -> _Index:
        try:
            if not any(entry.name == _INDEX for entry in folder.iterdir()):
                raise NotRegularFileError
            with open_regular(folder / _INDEX, stop_root=self.boundary) as (source, size):
                if size > _INDEX_LIMIT:
                    raise ValueError
                data = source.read(_INDEX_LIMIT + 1)
                if len(data) > _INDEX_LIMIT:
                    raise ValueError
                index = _Index.model_validate_json(data)
            if self.anchor.name == "profile.md" and index.work_item is not None:
                raise ValueError
            return index
        except (OSError, ValueError):
            note = " Look at the file before you change this pack." if changing else ""
            raise ValueError(f"The index of pack {folder.name} is damaged.{note}") from None

    @staticmethod
    def _pack(folder: Path, index: _Index, entries: dict[str, int]) -> dict[str, object]:
        files = [{"name": name, "size": size} for name, size in sorted(entries.items(), key=lambda entry: _key(entry[0])) if name != _INDEX and not _UNFINISHED.fullmatch(name)]
        return {"id": folder.name, **index.model_dump(exclude_none=True), "files": files}

    def list(self, identifier: str | None = None) -> dict[str, object]:
        self._check_folder()
        if identifier is not None:
            self._path(identifier)
        packs = []
        tags = set()
        problems = []
        found = False
        for key in sorted(self.ids()):
            try:
                folder = self._path(key)
                if all(_UNFINISHED.fullmatch(entry.name) for entry in folder.iterdir()):
                    _entries(folder)
                    continue
                found = found or key == identifier
                index = self._index(folder, changing=False)
                tags.update(index.tags)
                entries = _entries(folder)
                if identifier is None or key == identifier:
                    packs.append((not index.pinned, _key(index.title), key, self._pack(folder, index, entries)))
            except FileNotFoundError:
                continue
            except ValueError as error:
                found = found or key == identifier
                problems.append({"id": key, "message": str(error)})
        if identifier is not None and not found:
            raise ValueError(_NO_PACK)
        return {"folder": str(self.folder), "packs": [pack[-1] for pack in sorted(packs)], "tagsInUse": sorted(tags), "problems": problems}

    def create(self, **fields: object) -> dict[str, object]:
        with self._changing():
            index = self._updated({}, fields)
            folder = self.folder / new_id(self.folder, "")
            folder.mkdir(parents=True, exist_ok=False)
            return self._save(folder, index, {}, fields)

    def change(self, identifier: str, **fields: object) -> dict[str, object]:
        with self._changing():
            folder = self._path(identifier)
            index = self._index(folder, changing=True)
            entries = _entries(folder)
            if not any(value is not None for value in fields.values()):
                return {"pack": self._pack(folder, index, entries)}
            updated = self._updated(index.model_dump(), fields)
            return self._save(folder, updated, entries, fields)

    def _updated(self, values: dict[str, object], fields: dict[str, object]) -> _Index:
        if fields.get("workItem") not in (None, "") and self.anchor.name == "profile.md":
            raise ValueError(_GUARDIAN_WORK)
        for key, value in fields.items():
            if value is not None:
                values[key] = None if key in {"description", "workItem"} and value == "" else value
        if isinstance(tags := fields.get("tags"), list):
            if len(tags) > 10:
                raise ValueError(_INVALID_FIELDS["tags"])
            values["tags"] = list(dict.fromkeys(tag.removeprefix("#").lower() for tag in tags))
        try:
            return _Index.model_validate(values)
        except ValidationError as error:
            field = str(error.errors()[0]["loc"][0])
            raise ValueError(_INVALID_FIELDS[field]) from None

    def _save(self, folder: Path, index: _Index, entries: dict[str, int], fields: dict[str, object]) -> dict[str, object]:
        _write(folder / _INDEX, lambda target: target.write(index.model_dump_json(exclude_none=True).encode()))
        result: dict[str, object] = {"pack": self._pack(folder, index, entries)}
        if fields.get("tags") is not None:
            result["tagsInUse"] = self.list()["tagsInUse"]
        return result

    def delete(self, identifier: str) -> dict[str, object]:
        with self._changing():
            folder = self._path(identifier)
            try:
                entries = _entries(folder)
            except NotRegularFileError:
                raise ValueError(_DELETE_CONTENT) from None
            if any(not _UNFINISHED.fullmatch(name) for name in entries):
                self._index(folder, changing=True)
            try:
                clear_folder(folder, last=_INDEX, files=entries)
                folder.rmdir()
            except FolderEntryBusyError as error:
                raise _busy(error.entry) from None
            except NotRegularFileError:
                raise ValueError(_DELETE_CONTENT) from None
            return {"deleted": identifier}

    def _file_change(self, identifier: str, name: str | None, operation: Callable[[Path], object], *, adding: bool = False) -> dict[str, object]:
        with self._changing():
            folder = self._path(identifier)
            index = self._index(folder, changing=True)
            entries = _entries(folder)
            if adding:
                if name is None:
                    raise ValueError("Give the file a name.")
                target = _new_name(folder, name)
            else:
                target = next((folder / entry for entry in entries if entry == name and entry != _INDEX and not _UNFINISHED.fullmatch(entry)), None)
                if target is None:
                    raise ValueError("The pack has no file with this name.")
            operation(target)
            return {"pack": self._pack(folder, index, _entries(folder))}

    def add_file(self, identifier: str, name: str | None, *, path: str | None, text: str | None, home: Path, guardian: str) -> dict[str, object]:
        if name is None and path is not None and text is None:
            name = Path(path).name
        return self._copy_file(identifier, name, path, text, home, guardian, adding=True)

    def replace_file(self, identifier: str, name: str, *, path: str | None, text: str | None, home: Path, guardian: str) -> dict[str, object]:
        return self._copy_file(identifier, name, path, text, home, guardian, adding=False)

    def _copy_file(self, identifier: str, name: str | None, path: str | None, text: str | None, home: Path, guardian: str, *, adding: bool) -> dict[str, object]:
        if (path is None) == (text is None):
            raise ValueError("Give the path of a file or its text, one of the two.")

        def copy(target: Path) -> None:
            def write(output: IO[bytes]) -> None:
                with _source(path, text, home, guardian) as (source, size):
                    if size > _FILE_LIMIT:
                        raise ValueError(_LARGE_FILE)
                    _copy(source, output, size)

            # A source can be the target itself. Close it before the atomic swap on Windows.
            _write(target, write)

        return self._file_change(identifier, name, copy, adding=adding)

    def rename_file(self, identifier: str, name: str, new_name: str) -> dict[str, object]:
        def rename(source: Path) -> None:
            target = _new_name(source.parent, new_name, source)
            retry_busy(lambda: replace_path(source, target), lambda error: _busy(source.name) if isinstance(error, PermissionError) else error)

        return self._file_change(identifier, name, rename)

    def remove_file(self, identifier: str, name: str) -> dict[str, object]:
        def remove(source: Path) -> None:
            try:
                clear_folder(source.parent, last=_INDEX, files=(source.name,))
            except FolderEntryBusyError:
                raise _busy(source.name) from None

        return self._file_change(identifier, name, remove)


@contextmanager
def _source(path: str | None, text: str | None, home: Path, guardian: str) -> Iterator[tuple[IO[bytes], int]]:
    if path is None:
        data = (text or "").encode()
        with BytesIO(data) as source:
            yield source, len(data)
        return
    source_path = Path(path)
    if not plain_local_path(source_path):
        raise ValueError(_PLAIN_FILE)
    legion = home / ".legion"
    try:
        resolved = resolve_directory(source_path)
        protected = _within(resolved, legion) and not (_within(resolved, legion / "temp") or _within(resolved, legion / "guardians" / guardian))
    except (OSError, RuntimeError, ValueError):
        raise ValueError(_PLAIN_FILE) from None
    if protected:
        raise ValueError(_PRIVATE_SOURCE)
    try:
        with open_regular(source_path) as opened:
            yield opened
    except NotRegularFileError:
        raise ValueError(_PLAIN_FILE) from None


def _within(path: Path, folder: Path) -> bool:
    # File identity also catches aliases on case-insensitive volumes.
    depth = len(path.parts) - len(folder.parts)
    if depth > 0:
        with suppress(FileNotFoundError):
            return path.parents[depth - 1].samefile(folder)
    return False


def _copy(source: IO[bytes], output: IO[bytes], size: int) -> None:
    remaining = size
    while remaining:
        try:
            data = source.read(min(remaining, 1024**2))
        except OSError:
            raise ValueError(_PLAIN_FILE) from None
        if not data:
            raise ValueError(_PLAIN_FILE)
        output.write(data)
        remaining -= len(data)


def project_packs(main: Path) -> Packs:
    anchor = main / ".legion"
    return Packs(anchor / "docs", main, anchor)


def guardian_packs(home: Path, identifier: str) -> Packs:
    folder = home / ".legion/guardians" / identifier
    return Packs(folder / "docs", home, folder / "profile.md")


def new_packs_since(current: set[str], shown: set[str]) -> str | None:
    if added := sorted(current - shown):
        return f"New packs since the question: {', '.join(added)}. Start again to review them."
    return None
