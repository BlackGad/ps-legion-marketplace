import hashlib
import os
import re
import stat
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from legion.core import _files
from legion.core._home import (
    full_path,
    is_reparse_stat,
    owner_path_safe,
    resolve_directory,
)
from legion.core._service_contract import SERVICE_FOLDER
from legion.services.post._error import PostError
from legion.services.post._manifest import Manifest
from legion.services.post._part import Attachment, Part

POST_FOLDER = SERVICE_FOLDER / "post"
PLANNED_FOLDER = SERVICE_FOLDER / "planned"
_INDEX_NAME = "index.sqlite3"
_MANIFEST = "manifest.json"
_PACK_FOLDER = re.compile(r"(?:stage|pack|retired)-[0-9a-f]{32}")


def _root(home: Path, place: Path = POST_FOLDER) -> Path:
    lexical = full_path(home) / place
    if not owner_path_safe(lexical, Path(lexical.anchor)):
        raise PostError("Post storage path contains a link", code="unavailable")
    return resolve_directory(lexical)


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        descriptor = os.open(path, os.O_RDONLY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _regular(path: Path) -> bool:
    info = path.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not is_reparse_stat(info)


def part_read_error(part: Part, error: OSError) -> PostError:
    reason = f"The file {part.display_name} is in use." if isinstance(error, PermissionError) else f"Post could not read file {part.display_name}."
    return PostError(f"{reason} Try again.", code="unavailable")


class PackFiles:
    def __init__(self, home: Path, place: Path = POST_FOLDER) -> None:
        self.root = _root(home, place)
        # Deleted letters whose files another program still holds open, oldest try first.
        self._held: dict[str, None] = {}
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        _sync_directory(self.root.parent)
        self.check()

    def check(self) -> None:
        info = self.root.lstat()
        if is_reparse_stat(info) or not stat.S_ISDIR(info.st_mode):
            raise PostError("Post storage needs a directory without links.", code="unavailable")
        if os.name != "nt" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
            raise PostError("Post storage must be private to its owner", code="unavailable")

    def recover(self, indexed: set[str] | None = None) -> None:
        for folder in self.root.iterdir():
            if not _PACK_FOLDER.fullmatch(folder.name):
                continue
            if not folder.name.startswith("pack-") or (indexed is not None and folder.name[5:] not in indexed):
                with suppress(OSError):
                    self._remove(folder)

    def index(self) -> Path:
        return self._index_at(self.root)

    @staticmethod
    def existing_index(home: Path) -> Path | None:
        root = _root(home)
        try:
            root.stat()
        except FileNotFoundError:
            return None
        index = PackFiles._index_at(root)
        try:
            index.stat()
        except FileNotFoundError:
            return None
        return index

    @staticmethod
    def _index_at(root: Path) -> Path:
        database = root / _INDEX_NAME
        for name in (_INDEX_NAME, f"{_INDEX_NAME}-journal", f"{_INDEX_NAME}-wal", f"{_INDEX_NAME}-shm"):
            file = root / name
            with suppress(FileNotFoundError):
                if not _regular(file):
                    raise PostError("Post index has an unsafe file", code="unavailable")
                if file != database and not database.exists():
                    raise PostError("Post index is missing beside its side files", code="unavailable")
        if not database.exists() and PackFiles.packs(root):
            raise PostError("Post index is missing beside stored packs", code="unavailable")
        return database

    @staticmethod
    def packs(root: Path) -> set[str]:
        return {entry.name.removeprefix("pack-") for entry in root.iterdir() if entry.name.startswith("pack-")}

    @staticmethod
    def planned_ids(home: Path) -> set[str] | None:
        try:
            return PackFiles.packs(_root(home, PLANNED_FOLDER))
        except FileNotFoundError:
            return None

    def require_pack(self, letter_id: str) -> Path:
        folder = self.root / f"pack-{letter_id}"
        info = folder.lstat()
        if is_reparse_stat(info) or not stat.S_ISDIR(info.st_mode):
            raise PostError("Letter pack has a missing or damaged folder", code="unavailable")
        return folder

    @contextmanager
    def stage(self, letter_id: str, manifest: bytes) -> Iterator[Path]:
        folder = self.root / f"stage-{letter_id}"
        folder.mkdir(mode=0o700)
        try:
            with (folder / _MANIFEST).open("xb") as output:
                output.write(manifest)
                output.flush()
                os.fsync(output.fileno())
            yield folder
        finally:
            with suppress(OSError):
                self._remove(folder)

    def publish(self, stage: Path, letter_id: str, *, write_through: bool = False) -> None:
        _sync_directory(stage)
        _files.move(stage, self.root / f"pack-{letter_id}", write_through=write_through)
        _sync_directory(self.root)

    def retire(self, letter_id: str) -> None:
        retired = self.root / f"retired-{letter_id}"
        _files.move(self.root / f"pack-{letter_id}", retired, write_through=True)
        _sync_directory(self.root)
        self._release(retired.name)

    def manifest_data(self, letter_id: str) -> bytes:
        folder = self.root / f"pack-{letter_id}"
        path = folder / _MANIFEST
        if is_reparse_stat(folder.lstat()) or not _regular(path):
            raise ValueError
        return _files.read_bytes(path)

    def manifest(self, letter_id: str, digest: str) -> Manifest:
        try:
            data = self.manifest_data(letter_id)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            return Manifest.model_validate_json(data)
        except (OSError, ValueError):
            raise PostError("Letter pack has a missing or damaged manifest", code="unavailable") from None

    def attachment(self, letter_id: str, manifest: Manifest, part_id: str, *, preserve_io: bool = False) -> Attachment:
        for index, part in enumerate(manifest.parts):
            if part.part_id == part_id:
                try:
                    return self.open_part(letter_id, index, part, preserve_io=preserve_io)
                except OSError as error:
                    raise part_read_error(part, error) from None
        raise PostError("Attachment not found", code="missing")

    def open_part(self, letter_id: str, index: int, part: Part, *, preserve_io: bool = False) -> Attachment:
        folder = self.root / f"pack-{letter_id}"
        path = folder / f"part-{index}"
        damaged = f"The file {part.display_name} could not be read." if preserve_io else "Letter pack has a missing or damaged attachment"
        try:
            if is_reparse_stat(folder.lstat()) or not _regular(path) or path.stat().st_size != part.size:
                raise PostError(damaged, code="unavailable")
            return Attachment(part, _files.open_read(path), path)
        except OSError as error:
            if preserve_io and not isinstance(error, FileNotFoundError):
                raise
            raise PostError(damaged, code="unavailable") from None

    def release(self, letter_ids: Iterable[str]) -> None:
        for letter_id in letter_ids:
            self._release(f"pack-{letter_id}")

    def _release(self, folder: str) -> None:
        try:
            self._remove(self.root / folder)
        except OSError:
            self._held[folder] = None

    def retry_released(self, limit: int) -> None:
        for folder in list(self._held)[:limit]:
            self._held.pop(folder, None)
            self._release(folder)

    def _remove(self, folder: Path) -> None:
        with suppress(FileNotFoundError):
            info = folder.lstat()
            if is_reparse_stat(info) or not stat.S_ISDIR(info.st_mode):
                return
            files = list(folder.iterdir())
            for path in files:
                if path.name != _MANIFEST and not re.fullmatch(r"part-[0-9]+", path.name):
                    return
                with suppress(FileNotFoundError):
                    if not _regular(path):
                        return
            # One try: a held pack stays queued, and the next start sweeps it too.
            for path in files:
                path.unlink(missing_ok=True)  # file-ok: a sweep tries once
            folder.rmdir()  # file-ok: a sweep tries once
            _sync_directory(self.root)
