import errno
import os
import re
import stat
import unicodedata
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from time import sleep
from typing import IO, Annotated

from filelock import FileLock, Timeout

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
)

from legion.core import _files
from legion.core._attachment_inbox import windows_device_name
from legion.core._clear_folder import FolderEntryBusyError, delete_entry
from legion.core._home import (
    is_reparse_stat,
    owner_path_safe,
    resolve_directory,
)
from legion.core._regular_file import NotRegularFileError, open_regular, plain_local_path
from legion.core._strategy_models import (
    Description,
    TimestampId,
    Title,
)
from legion.services.artifacts._file_kinds import FILE_LIMIT, READ_FAILED, size_limit
from legion.services.repository._guard import GuardBusyError, guard
from legion.services.strategy._places import new_id

_INDEX = "index.json"
_INDEX_LIMIT = 16 * 1024
_MAX_FOLDERS = 3
_NAME_CHARS = 100
_NAME_BYTES = 200
_UNFINISHED = re.compile(r"\..+\.[a-z0-9_]{8}\.tmp")
_KEEP_STAGE = re.compile(r"\.keep-[a-z0-9_]{8}")
_COPY_DIFFERS = "An artifact already uses this address and its files differ. Nothing was saved."
_ID = TypeAdapter(TimestampId)
_NO_PACK = "No artifact has this ID. List the artifacts first."
_LINK = "The artifacts folder is a link. Use a real folder."
_DELETE_CONTENT = "This artifact holds a link, or folders more than three deep. Legion deletes only what it can show. Look inside first."
_GONE = "This project or Guardian is no longer here. Nothing was changed."
_PLAIN_FILE = "This is not a plain file that Legion can read."
_PRIVATE_SOURCE = "This file is in Legion's own folder. Only files from your own Guardian folder or from temp can be added."
_LARGE_FILE = "This file is larger than 100 MiB. Keep it elsewhere and write in the artifact where it is."
_BAD_NAME = 'This name cannot be used for a file. Use up to 100 characters without / \\ : * ? " < > | or invisible characters, without a dot or space at the start or end.'
_TOO_DEEP = "A file can be at most three folders deep."
_INDEX_NAME = "This name belongs to the artifact itself. Choose another one."
_TAKEN = "The artifact already has a file with this name. Replace that file or choose another name."
BUSY = "Another session is changing files here. Try again."
_INVALID_FIELDS = {
    "title": "Give the artifact a title of 1 to 60 characters on one line.",
    "description": "Keep the description on one line, up to 200 characters. Put longer text in a file.",
    "tags": "A tag is one word of up to 30 letters, digits or hyphens. An artifact has at most 10 tags.",
}


class _Index(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, serialize_by_alias=True)

    title: Title
    description: Description | None = None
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


class PackNotFoundError(ValueError):
    # The pack or its owner is gone.
    pass


class PackFileTooLargeError(ValueError):
    pass


def _busy(name: str) -> ValueError:
    return ValueError(f"{name} is open in another program. Close it and try again.")


def _write(target: Path, write: Callable[[IO[bytes]], object], *, verify: Callable[[], bool] | None = None, changed: str = _TAKEN) -> None:
    try:
        _files.write_stream(target, write, verify=verify)
    except _files.FileChangedError:
        raise ValueError(changed) from None
    except PermissionError:
        raise _busy(target.name) from None


def _check_part(name: str) -> None:
    # Cf, Zl and Zp are invisible: with them "a\u202etxt.exe" is shown as "aexe.txt".
    if not (
        1 <= len(name) <= _NAME_CHARS
        and not any(unicodedata.category(char) in {"Cc", "Cs", "Cf", "Zl", "Zp"} for char in name)
        and len(name.encode()) <= _NAME_BYTES
        and not name.startswith((".", " "))
        and not name.endswith((".", " "))
        and not any(char in name for char in '/\\:*?"<>|')
        and not windows_device_name(name)
    ):
        raise ValueError(_BAD_NAME)


def _copy_name(name: str, used: set[str]) -> str:
    clean = "".join("_" if char in '/\\:*?"<>|' or unicodedata.category(char) in {"Cc", "Cs", "Cf", "Zl", "Zp"} else char for char in name)
    clean = clean.strip(" .") or "file"
    if windows_device_name(clean):
        clean = "_" + clean
    path = PurePosixPath(clean)
    stem, extension = path.stem, path.suffix
    if len(extension.encode()) > 40:
        stem, extension = clean, ""
    number = 1
    while True:
        suffix = ("" if number == 1 else f"-{number}") + extension
        base = stem[: _NAME_CHARS - len(suffix)].encode()[: _NAME_BYTES - len(suffix.encode())].decode(errors="ignore")
        if not suffix:
            base = base.rstrip(" .")
        candidate = (base or "file") + suffix
        if _key(candidate) not in used and not windows_device_name(candidate):
            used.add(_key(candidate))
            return candidate
        number += 1


def copy_names(names: Iterator[str]) -> list[str]:
    used = {_INDEX}
    return [_copy_name(name, used) for name in names]


def _file_version(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@lru_cache(maxsize=4096)
def _copy_digest(path: Path, boundary: Path, version: tuple[int, ...]) -> str:
    with open_regular(path, stop_root=boundary) as (source, _):
        digest = sha256()
        for chunk in iter(lambda: source.read(1024**2), b""):
            digest.update(chunk)
        if _file_version(path.lstat()) != version:
            raise ValueError(READ_FAILED)
        return digest.hexdigest()


# The place for a new file: `name` is a file name, or a path with `/` whose folders may not exist yet.
def _new_name(folder: Path, name: str, previous: Path | None = None) -> Path:
    parts = name.split("/")
    if _key(parts[0].rstrip(" .")) == _INDEX:
        raise ValueError(_INDEX_NAME)
    if len(parts) > _MAX_FOLDERS + 1:
        raise ValueError(_TOO_DEEP)
    for part in parts:
        _check_part(part)
    parent = folder
    for depth, part in enumerate(parts):
        target = parent / part
        occupied = os.path.lexists(target)
        if depth == 0 and occupied:
            with suppress(FileNotFoundError):
                if target.samefile(folder / _INDEX):
                    raise ValueError(_INDEX_NAME)
        entries = parent.iterdir() if parent.is_dir() else ()
        alike = [entry.name for entry in entries if str(entry) != str(previous) and _key(entry.name) == _key(part)]
        if depth < len(parts) - 1:
            # A folder on the way is new, or it has exactly this name.
            if (occupied or alike) and not (alike == [part] and target.is_dir()):
                raise ValueError(_TAKEN)
        elif alike or (occupied and (previous is None or not target.samefile(previous))):
            raise ValueError(_TAKEN)
        parent = target
    return parent


# A folder exists only through its files: take away the ones that `path` leaves empty.
def _prune(folder: Path, path: Path) -> None:
    for parent in path.parents:
        if parent == folder:
            return
        try:
            _files.delete_folder(parent)
        except FileNotFoundError:
            continue
        except OSError:
            return


def _entry_problem(name: str) -> NotRegularFileError:
    return NotRegularFileError(f"Artifact {name} holds something that is not a plain file with a readable name.")


# Every file and folder by its path with `/`. A link or a special file has None.
# Folders are read down to three deep; a deeper one is listed and not entered.
def _entries(folder: Path) -> dict[str, os.stat_result | None]:
    found = {}
    waiting = [(folder, "")]
    try:
        while waiting:
            current, prefix = waiting.pop()
            try:
                entries = list(current.iterdir())
            except FileNotFoundError:
                continue
            for entry in entries:
                info = entry.lstat()
                name = prefix + entry.name
                name.encode()
                plain = not is_reparse_stat(info) and (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode))
                found[name] = info if plain else None
                if plain and stat.S_ISDIR(info.st_mode) and name.count("/") < _MAX_FOLDERS:
                    waiting.append((entry, name + "/"))
    except (OSError, UnicodeError):
        raise _entry_problem(folder.name) from None
    return found


def _is_folder(info: os.stat_result | None) -> bool:
    return info is not None and stat.S_ISDIR(info.st_mode)


# The name a write uses until it is done: such a file is not listed.
def _unfinished(name: str) -> bool:
    return _UNFINISHED.fullmatch(name.rpartition("/")[2]) is not None


def _file_entry(name: str, info: os.stat_result | None) -> bool:
    return info is not None and not _is_folder(info) and name != _INDEX and not _unfinished(name)


def _populated(entries: dict[str, os.stat_result | None]) -> bool:
    return any(info is None or not (_is_folder(info) or _unfinished(name)) for name, info in entries.items())


# An empty folder, or one that is too deep and so was not entered.
def _has_odd_folder(entries: dict[str, os.stat_result | None]) -> bool:
    parents = {name.rpartition("/")[0] for name in entries}
    return any(_is_folder(info) and name not in parents for name, info in entries.items())


class Packs:
    def __init__(self, folder: Path, boundary: Path, anchor: Path, *, guardian: bool = False) -> None:
        self.folder = folder
        self.boundary = boundary
        self.anchor = anchor
        self.guardian = guardian

    def _check_folder(self) -> None:
        if not owner_path_safe(self.folder, self.boundary):
            raise ValueError(_LINK)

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
            raise ValueError(BUSY) from None

    def _folders(self) -> Iterator[Path]:
        if not owner_path_safe(self.folder, self.boundary):
            return
        try:
            entries = list(self.folder.iterdir())
        except (FileNotFoundError, NotADirectoryError):
            return
        for entry in entries:
            if _id_ok(entry.name):
                with suppress(FileNotFoundError):
                    if stat.S_ISDIR(entry.stat().st_mode):
                        yield entry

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
            raise ValueError(_LINK)
        if not path.is_dir():
            raise PackNotFoundError(_NO_PACK)
        return path

    def _index(self, folder: Path, entries: dict[str, os.stat_result | None], *, changing: bool) -> tuple[_Index, bytes]:
        try:
            if _INDEX not in entries:
                raise NotRegularFileError
            with open_regular(folder / _INDEX, stop_root=self.boundary) as (source, _size):
                data = source.read(_INDEX_LIMIT + 1)
                if len(data) > _INDEX_LIMIT:
                    raise ValueError
                index = _Index.model_validate_json(data)
        except (OSError, ValueError):
            note = " Look at the file before you change this artifact." if changing else ""
            raise ValueError(f"The index of artifact {folder.name} is damaged.{note}") from None
        if changing and None in entries.values():
            raise _entry_problem(folder.name)
        return index, data

    @staticmethod
    def _pack(folder: Path, index: _Index, entries: dict[str, os.stat_result | None], *, versions: bool = False) -> dict[str, object]:
        if None in entries.values():
            raise _entry_problem(f'"{index.title}"')
        files = []
        for name, info in sorted(entries.items(), key=lambda entry: _key(entry[0])):
            if info is None or not _file_entry(name, info):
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
                    index, _ = self._index(folder, entries, changing=False)
                    pack = self._pack(folder, index, entries, versions=versions)
                    if identifier is None or folder.name == identifier:
                        packs.append((not index.pinned, _key(index.title), folder.name, pack))
                    if _has_odd_folder(entries):
                        problems.append({"id": folder.name, "message": f'Artifact "{index.title}" holds a folder that is empty or more than three deep.'})
                    if any(not _is_folder(info) and _unfinished(name) for name, info in entries.items()):
                        problems.append({"id": folder.name, "message": f'Artifact "{index.title}" holds an unfinished file.'})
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

    # One pack without reading the others; None when it is gone or damaged.
    def find(self, identifier: str) -> dict[str, object] | None:
        try:
            folder = self._path(identifier)
            entries = _entries(folder)
            return self._pack(folder, self._index(folder, entries, changing=False)[0], entries)
        except (OSError, ValueError):
            return None

    def read(self, identifier: str, name: str, *, download: bool = False) -> tuple[bytes | None, str | None]:
        try:
            self._check_folder()
        except ValueError:
            raise FileNotFoundError from None
        folder = next((entry for entry in self._folders() if entry.name == identifier), None)
        if folder is None or not owner_path_safe(folder, self.boundary):
            raise FileNotFoundError
        try:
            entries = _entries(folder)
        except ValueError:
            return None, READ_FAILED
        if not _file_entry(name, entries.get(name)):
            raise FileNotFoundError
        if None in entries.values():
            return None, READ_FAILED
        try:
            self._index(folder, entries, changing=False)
        except ValueError:
            return None, READ_FAILED
        target = folder / name
        limit, oversized = size_limit(name, download=download)
        try:
            with open_regular(target, stop_root=self.boundary) as (source, size):
                if size > limit:
                    return None, oversized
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

    def matching_copy(self, identifier: str, files: dict[str, tuple[int, str]]) -> dict[str, object] | None:
        try:
            folder = self._path(identifier)
            entries = _entries(folder)
            index, _ = self._index(folder, entries, changing=False)
            if set(entries) != {*files, _INDEX}:
                return None
            for name, (size, digest) in files.items():
                info = entries[name]
                if info is None or not _file_entry(name, info) or info.st_size != size:
                    return None
                if _copy_digest(folder / name, self.boundary, _file_version(info)) != digest:
                    return None
            return self._pack(folder, index, entries)
        except (OSError, ValueError):
            return None

    def _clear_keep_stages(self) -> None:
        for stage in self.folder.iterdir():
            if _KEEP_STAGE.fullmatch(stage.name) and stage.is_dir() and owner_path_safe(stage / ".active", self.boundary):
                try:
                    with FileLock(stage / ".active", timeout=0):
                        pass
                    delete_entry(self.folder, stage)
                except (OSError, Timeout):
                    continue

    @contextmanager
    def _keep_stage(self) -> Iterator[Path]:
        with self._changing():
            self.folder.mkdir(parents=True, exist_ok=True)
            self._clear_keep_stages()
            stage = Path(tempfile.mkdtemp(prefix=".keep-", dir=self.folder))
            active = FileLock(stage / ".active")
            active.acquire(timeout=0)
        try:
            payload = stage / "pack"
            payload.mkdir()
            yield payload
        finally:
            active.release()
            with suppress(OSError):
                delete_entry(self.folder, stage)

    def create_with_files(self, identifier: str, title: str, description: str, files: dict[str, tuple[int, str]], save: Callable[[str, Path], None], confirm: Callable[[], None]) -> dict[str, object]:
        folder = self.folder / _ID.validate_python(identifier)
        if not os.path.lexists(folder):
            if any(size > FILE_LIMIT for size, _ in files.values()):
                raise PackFileTooLargeError(_LARGE_FILE)
            index = self._updated({}, {"title": title, "description": description})
            with self._keep_stage() as stage:
                for name in files:
                    save(name, stage / name)
                entries = _entries(stage)
                self._save(stage, index, entries, {})
                with self._changing():
                    if not os.path.lexists(folder):
                        confirm()
                        _files.move(stage, folder)
                        return self._pack(folder, index, entries)
        confirm()
        if match := self.matching_copy(identifier, files):
            return match
        raise ValueError(_COPY_DIFFERS)

    def change(self, identifier: str, *, confirm: Callable[[], None] | None = None, **fields: object) -> dict[str, object]:
        with self._changing():
            folder = self._path(identifier)
            entries = _entries(folder)
            index, original = self._index(folder, entries, changing=True)
            updated = self._updated(index.model_dump(), fields)
            if confirm is not None:
                confirm()
            return self._save(folder, updated, entries, fields, changed=updated != index, original=original)

    def _updated(self, values: dict[str, object], fields: dict[str, object]) -> _Index:
        for key, value in fields.items():
            if value is not None:
                values[key] = None if key == "description" and value == "" else value
        if isinstance(tags := fields.get("tags"), list):
            if len(tags) > 10:
                raise ValueError(_INVALID_FIELDS["tags"])
            values["tags"] = list(dict.fromkeys(unicodedata.normalize("NFC", tag.removeprefix("#").lower()) for tag in tags))
        try:
            return _Index.model_validate(values)
        except ValidationError as error:
            field = str(error.errors()[0]["loc"][0])
            raise ValueError(_INVALID_FIELDS[field]) from None

    def _save(self, folder: Path, index: _Index, entries: dict[str, os.stat_result | None], fields: dict[str, object], *, changed: bool = True, original: bytes | None = None) -> dict[str, object]:
        if changed:
            # Every caller without `original` creates the index.
            path = folder / _INDEX
            _write(path, lambda target: target.write(index.model_dump_json(exclude_none=True).encode()), verify=_files.unchanged(path, original), changed=BUSY)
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
                if None in entries.values() or any(_is_folder(info) and name.count("/") == _MAX_FOLDERS for name, info in entries.items()):
                    raise NotRegularFileError
                if _populated(entries):
                    index, _ = self._index(folder, entries, changing=True)
                # The files first, then the folders from the deepest up, and the index last.
                for name, info in sorted(entries.items(), key=lambda entry: (entry[0] == _INDEX, _is_folder(entry[1]), -entry[0].count("/"))):
                    if _is_folder(info):
                        _files.delete_folder(folder / name)
                    else:
                        delete_entry(folder, folder / name, plain=True)
                _files.delete_folder(folder)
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
            index, _ = self._index(folder, entries, changing=True)
            if adding:
                if name is None:
                    raise ValueError("Give the file a name.")
                target = _new_name(folder, name)
            else:
                if name is None or not _file_entry(name, entries.get(name)):
                    raise ValueError("The artifact has no file with this name.")
                target = folder / name
            try:
                operation(target)
            except FolderEntryBusyError as error:
                raise _busy(error.entry) from None
            finally:
                _prune(folder, target)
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
            pack = self.folder / identifier

            def move() -> None:
                destination = _new_name(pack, new_name, source)
                try:
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    source.rename(destination)  # file-ok: the new name is checked before each try
                except OSError:
                    _prune(pack, destination)
                    raise

            try:
                _files.when_free(move)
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
        return f"New artifacts since the question: {', '.join(added)}. Start again to review them."
    return None
