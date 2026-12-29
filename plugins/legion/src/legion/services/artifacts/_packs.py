import errno
import os
import re
import stat
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from io import BytesIO
from pathlib import Path
from time import sleep
from typing import Annotated, IO

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
)

from legion.core._atomic_write import FileChangedError, atomic_write, retry_busy
from legion.core._attachment_inbox import windows_device_name
from legion.core._clear_folder import FolderEntryBusyError, delete_entry
from legion.core._home import (
    is_reparse_stat,
    owner_path_safe,
    resolve_directory,
)
from legion.core._regular_file import NotRegularFileError, open_regular, plain_local_path
from legion.core._text import decode_text
from legion.core._strategy_models import (
    Description,
    TaskKey,
    TimestampId,
    Title,
)
from legion.services.artifacts._file_kinds import (
    FILE_LIMIT,
    FILE_TOO_LARGE,
    NOT_TEXT,
    READ_FAILED,
    TEXT_LIMIT,
    TOO_LARGE,
    file_kind,
)
from legion.services.repository._guard import GuardBusyError, guard
from legion.services.strategy._places import new_id

_INDEX = "index.json"
_INDEX_LIMIT = 16 * 1024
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
_INDEX_NAME = "This name belongs to the pack itself. Choose another one."
_TAKEN = "The pack already has a file with this name. Replace that file or choose another name."
_GUARDIAN_WORK = "A Guardian's own pack belongs to no project, so it has no work item."
BUSY = "Another session is changing files here. Try again."
PIN_FAILED = "The pin could not be saved. Try again."
_INVALID_FIELDS = {
    "title": "Give the pack a title of 1 to 60 characters on one line.",
    "description": "Keep the description on one line, up to 200 characters. Put longer text in a file.",
    "tags": "A tag is one word of up to 30 letters, digits or hyphens. A pack has at most 10 tags.",
    "workItem": "Give the ID of a goal, milestone or backlog item, or a task as milestone ID/number.",
}


class _Index(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, serialize_by_alias=True)

    title: Title
    description: Description | None = None
    work_item: TimestampId | TaskKey | None = Field(None, alias="workItem")
    tags: Annotated[list[Annotated[str, Field(pattern=r"^[\p{L}\p{M}\p{Nd}-]{1,30}$")]], Field(max_length=10)] = Field(default_factory=list)
    pinned: bool = False


def _id_ok(identifier: str) -> bool:
    try:
        _ID.validate_python(identifier)
    except ValidationError:
        return False
    return True


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


class PackError(ValueError):
    # The message is safe to show to the owner.
    pass


class PackNotFoundError(PackError):
    # The pack or its owner is gone.
    pass


def _busy(name: str) -> PackError:
    return PackError(f"{name} is open in another program. Close it and try again.")


def _write(target: Path, write: Callable[[IO[bytes]], object], *, verify: Callable[[], bool] | None = None) -> None:
    try:
        retry_busy(lambda: atomic_write(target, write, verify=verify))
    except FileChangedError:
        raise PackError(_TAKEN) from None
    except PermissionError:
        raise _busy(target.name) from None


def _new_name(folder: Path, name: str, previous: Path | None = None) -> Path:
    target = folder / name
    if _key(name.rstrip(" .")) == _INDEX:
        raise ValueError(_INDEX_NAME)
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
    if occupied:
        with suppress(FileNotFoundError):
            if target.samefile(folder / _INDEX):
                raise ValueError(_INDEX_NAME)
    key = _key(name)
    previous_name = previous.name if previous is not None else None
    if any(entry.name != previous_name and _key(entry.name) == key for entry in folder.iterdir()):
        raise ValueError(_TAKEN)
    if occupied and (previous is None or not target.samefile(previous)):
        raise ValueError(_TAKEN)
    return target


def _entry_problem(folder: Path) -> NotRegularFileError:
    return NotRegularFileError(f"Pack {folder.name} holds something that is not a plain file with a readable name.")


def _entries(folder: Path) -> dict[str, os.stat_result | None]:
    files = {}
    try:
        entries = list(folder.iterdir())
    except FileNotFoundError:
        return files
    except OSError:
        raise _entry_problem(folder) from None
    try:
        for entry in entries:
            info = entry.lstat()
            entry.name.encode()
            files[entry.name] = None if is_reparse_stat(info) or not stat.S_ISREG(info.st_mode) else info
    except (OSError, UnicodeError):
        raise _entry_problem(folder) from None
    return files


def _file_entry(name: str) -> bool:
    return name != _INDEX and not _UNFINISHED.fullmatch(name)


def _populated(entries: dict[str, os.stat_result | None]) -> bool:
    return any(info is None or not _UNFINISHED.fullmatch(name) for name, info in entries.items())


class Packs:
    def __init__(self, folder: Path, boundary: Path, anchor: Path, *, guardian: bool = False) -> None:
        self.folder = folder
        self.boundary = boundary
        self.anchor = anchor
        self.guardian = guardian

    def _check_folder(self) -> None:
        if not owner_path_safe(self.folder, self.boundary):
            raise PackError(_LINK)

    @contextmanager
    def _changing(self) -> Iterator[None]:
        def check_anchor() -> None:
            self._check_folder()
            exists = self.anchor.is_file() if self.guardian else self.anchor.is_dir()
            if not exists or not owner_path_safe(self.anchor, self.boundary):
                raise PackNotFoundError(_GONE)

        check_anchor()
        try:
            with guard(self.boundary):
                check_anchor()
                yield
        except GuardBusyError:
            raise PackError(BUSY) from None

    def _folders(self) -> Iterator[Path]:
        if owner_path_safe(self.folder, self.boundary) and self.folder.is_dir():
            yield from (entry for entry in self.folder.iterdir() if _id_ok(entry.name) and entry.is_dir())

    def ids(self) -> set[str]:
        ids = set()
        for folder in self._folders():
            try:
                if not owner_path_safe(folder, self.boundary) or _populated(_entries(folder)):
                    ids.add(folder.name)
            except NotRegularFileError:
                ids.add(folder.name)
        return ids

    def _path(self, identifier: str) -> Path:
        if not _id_ok(identifier):
            raise PackNotFoundError(_NO_PACK)
        path = self.folder / identifier
        if not owner_path_safe(path, self.boundary):
            raise PackError(_LINK)
        if not path.is_dir():
            raise PackNotFoundError(_NO_PACK)
        return path

    def _index(self, folder: Path, entries: dict[str, os.stat_result | None], *, changing: bool) -> _Index:
        try:
            if _INDEX not in entries:
                raise NotRegularFileError
            with open_regular(folder / _INDEX, stop_root=self.boundary) as (source, _size):
                data = source.read(_INDEX_LIMIT + 1)
                if len(data) > _INDEX_LIMIT:
                    raise ValueError
                index = _Index.model_validate_json(data)
            if self.guardian and index.work_item is not None:
                raise ValueError
        except (OSError, ValueError):
            note = " Look at the file before you change this pack." if changing else ""
            raise PackError(f"The index of pack {folder.name} is damaged.{note}") from None
        if changing and None in entries.values():
            raise _entry_problem(folder)
        return index

    @staticmethod
    def _pack(folder: Path, index: _Index, entries: dict[str, os.stat_result | None], *, versions: bool = False) -> dict[str, object]:
        if None in entries.values():
            raise _entry_problem(folder)
        files = []
        for name, info in sorted(entries.items(), key=lambda entry: _key(entry[0])):
            if info is None or not _file_entry(name):
                continue
            file: dict[str, object] = {"name": name, "size": info.st_size}
            if versions:
                file["version"] = f"{info.st_size}:{info.st_mtime_ns}"
            files.append(file)
        return {"id": folder.name, **index.model_dump(exclude_none=True), "files": files}

    def list(self, identifier: str | None = None, *, versions: bool = False) -> dict[str, object]:
        self._check_folder()
        if identifier is not None:
            self._path(identifier)
        packs = []
        tags = set()
        problems = []
        found = False
        for folder in sorted(self._folders()):
            for attempt in range(2):
                index = None
                try:
                    if not owner_path_safe(folder, self.boundary):
                        raise ValueError(_LINK)
                    entries = _entries(folder)
                    if not _populated(entries):
                        break
                    index = self._index(folder, entries, changing=False)
                    pack = self._pack(folder, index, entries, versions=versions)
                    if identifier is None or folder.name == identifier:
                        packs.append((not index.pinned, _key(index.title), folder.name, pack))
                except ValueError as error:
                    if attempt == 0:
                        sleep(0.025)  # wait-ok: retry a read that may have overlapped a file swap
                        continue
                    problems.append({"id": folder.name, "message": str(error)})
                if index is not None:
                    tags.update(index.tags)
                found = found or folder.name == identifier
                break
        if identifier is not None and not found:
            raise ValueError(_NO_PACK)
        return {"folder": str(self.folder), "packs": [pack[-1] for pack in sorted(packs)], "tagsInUse": sorted(tags), "problems": problems}

    def read_file(self, identifier: str, name: str) -> tuple[str | None, str | None]:
        limit = TEXT_LIMIT if file_kind(name) in {"text", "markdown"} else None
        data, problem = self.read_file_bytes(identifier, name, limit=limit)
        if data is None:
            return None, problem
        try:
            value, _ = decode_text(data)
        except UnicodeError:
            return None, NOT_TEXT
        return (None, NOT_TEXT) if "\0" in value else (value, None)

    def read_file_bytes(self, identifier: str, name: str, *, limit: int | None) -> tuple[bytes | None, str | None]:
        try:
            self._check_folder()
            folder = next((entry for entry in self._folders() if entry.name == identifier), None)
            if folder is None or not owner_path_safe(folder, self.boundary):
                raise FileNotFoundError
            entries = _entries(folder)
            if None in entries.values():
                raise FileNotFoundError
            self._index(folder, entries, changing=False)
        except ValueError:
            raise FileNotFoundError from None
        for listed, info in entries.items():
            if listed == name and _file_entry(listed) and info is not None:
                if info.st_nlink != 1:
                    return None, READ_FAILED
                target = folder / listed
                break
        else:
            raise FileNotFoundError
        if limit is None:
            return None, NOT_TEXT
        try:
            with open_regular(target, stop_root=self.boundary) as (source, size):
                if size > limit:
                    return None, TOO_LARGE if limit == TEXT_LIMIT else FILE_TOO_LARGE
                data = source.read(size)
                if len(data) != size:
                    return None, READ_FAILED
        except (NotRegularFileError, OSError):
            if not owner_path_safe(target, self.boundary) or not target.is_file():
                raise FileNotFoundError from None
            return None, READ_FAILED
        return data, None

    def create(self, **fields: object) -> dict[str, object]:
        with self._changing():
            index = self._updated({}, fields)
            folder = self.folder / new_id(self.folder, "")
            folder.mkdir(parents=True, exist_ok=False)
            return self._save(folder, index, {}, fields)

    def change(self, identifier: str, **fields: object) -> dict[str, object]:
        with self._changing():
            folder = self._path(identifier)
            entries = _entries(folder)
            index = self._index(folder, entries, changing=True)
            if not any(value is not None for value in fields.values()):
                return {"pack": self._pack(folder, index, entries)}
            updated = self._updated(index.model_dump(), fields)
            if fields.keys() == {"pinned"} and updated == index:
                return {"pack": self._pack(folder, index, entries)}
            return self._save(folder, updated, entries, fields)

    def _updated(self, values: dict[str, object], fields: dict[str, object]) -> _Index:
        if fields.get("workItem") not in (None, "") and self.guardian:
            raise ValueError(_GUARDIAN_WORK)
        for key, value in fields.items():
            if value is not None:
                values[key] = None if key in {"description", "workItem"} and value == "" else value
        if isinstance(tags := fields.get("tags"), list):
            if len(tags) > 10:
                raise ValueError(_INVALID_FIELDS["tags"])
            values["tags"] = list(dict.fromkeys(unicodedata.normalize("NFC", tag.removeprefix("#").lower()) for tag in tags))
        try:
            return _Index.model_validate(values)
        except ValidationError as error:
            field = str(error.errors()[0]["loc"][0])
            raise ValueError(_INVALID_FIELDS[field]) from None

    def _save(self, folder: Path, index: _Index, entries: dict[str, os.stat_result | None], fields: dict[str, object]) -> dict[str, object]:
        _write(folder / _INDEX, lambda target: target.write(index.model_dump_json(exclude_none=True).encode()))
        result: dict[str, object] = {"pack": self._pack(folder, index, entries)}
        if fields.get("tags") is not None:
            result["tagsInUse"] = self.list()["tagsInUse"]
        return result

    def delete(self, identifier: str) -> dict[str, object]:
        with self._changing():
            folder = self._path(identifier)
            index = None
            try:
                entries = _entries(folder)
                if None in entries.values():
                    raise NotRegularFileError
                if _populated(entries):
                    index = self._index(folder, entries, changing=True)
                for name in sorted(entries, key=lambda name: name == _INDEX):
                    delete_entry(folder, folder / name, plain=True)
                retry_busy(folder.rmdir)
            except FolderEntryBusyError as error:
                raise _busy(error.entry) from None
            except NotRegularFileError:
                raise ValueError(_DELETE_CONTENT) from None
            except PermissionError:
                raise _busy(folder.name) from None
            except OSError as error:
                if error.errno in {errno.ENOTEMPTY, errno.EEXIST}:
                    if index is not None:
                        self._save(folder, index, {}, {})
                    raise ValueError(BUSY) from None
                raise
            return {"deleted": identifier}

    def _file_change(self, identifier: str, name: str | None, operation: Callable[[Path], object], *, adding: bool = False) -> dict[str, object]:
        with self._changing():
            folder = self._path(identifier)
            entries = _entries(folder)
            index = self._index(folder, entries, changing=True)
            if adding:
                if name is None:
                    raise ValueError("Give the file a name.")
                target = _new_name(folder, name)
            else:
                if name is None or name not in entries or not _file_entry(name):
                    raise ValueError("The pack has no file with this name.")
                target = folder / name
            try:
                operation(target)
            except FolderEntryBusyError as error:
                raise _busy(error.entry) from None
            return {"pack": self._pack(folder, index, _entries(folder))}

    def put_file(self, identifier: str, name: str | None, *, path: str | None, text: str | None, home: Path, guardian: str, adding: bool) -> dict[str, object]:
        if (path is None) == (text is None):
            raise ValueError("Give the path of a file or its text, one of the two.")
        if adding and name is None and path is not None:
            name = Path(path).name

        def copy(target: Path) -> None:
            def write(output: IO[bytes]) -> None:
                with _source(path, text, home, guardian) as (source, size):
                    if size > FILE_LIMIT:
                        raise ValueError(_LARGE_FILE)
                    _copy(source, output, size)

            # A source can be the target itself. Close it before the atomic swap on Windows.
            _write(target, write, verify=(lambda: not os.path.lexists(target)) if adding else None)

        return self._file_change(identifier, name, copy, adding=adding)

    def rename_file(self, identifier: str, name: str, new_name: str) -> dict[str, object]:
        def rename(source: Path) -> None:
            try:
                retry_busy(lambda: source.rename(_new_name(source.parent, new_name, source)))
            except FileExistsError:
                raise ValueError(_TAKEN) from None
            except PermissionError:
                raise _busy(source.name) from None

        return self._file_change(identifier, name, rename)

    def remove_file(self, identifier: str, name: str) -> dict[str, object]:
        return self._file_change(identifier, name, lambda source: delete_entry(source.parent, source, plain=True))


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
    with suppress(FileNotFoundError):
        return folder.exists() and any(parent.samefile(folder) for parent in path.parents)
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
    return Packs(folder / "docs", home, folder / "profile.md", guardian=True)


def new_packs_since(current: set[str], shown: set[str]) -> str | None:
    if added := sorted(current - shown):
        return f"New packs since the question: {', '.join(added)}. Start again to review them."
    return None
