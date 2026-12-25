import hashlib
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from legion.core._atomic_write import retry_busy
from legion.core._home import (
    full_path,
    is_reparse,
    is_reparse_stat,
    owner_path_safe,
    resolve_directory,
)
from legion.core._service_contract import SERVICE_FOLDER
from legion.services.post._attachment import Attachment
from legion.services.post._error import PostError
from legion.services.post._manifest import Manifest
from legion.services.post._part import Part


POST_FOLDER = SERVICE_FOLDER / "post"
_INDEX_NAME = "index.sqlite3"
_MANIFEST = "manifest.json"
_PACK_FOLDER = re.compile(r"(?:stage|pack)-[0-9a-f]{32}")


def _root(home: Path) -> Path:
    lexical = full_path(home) / POST_FOLDER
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


class PackFiles:
    def __init__(self, home: Path) -> None:
        self.root = _root(home)
        # Deleted letters whose files another program still holds open, oldest try first.
        self._held: dict[str, None] = {}
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            info = self.root.stat()
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PostError("Post storage must be private to its owner", code="unavailable")

    def recover(self, indexed: set[str]) -> None:
        for folder in self.root.iterdir():
            if _PACK_FOLDER.fullmatch(folder.name) and (folder.name.startswith("stage-") or folder.name[5:] not in indexed):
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
        if not database.exists() and any(entry.name.startswith("pack-") for entry in root.iterdir()):
            raise PostError("Post index is missing beside stored packs", code="unavailable")
        return database

    def has_packs(self) -> bool:
        return any(entry.name.startswith("pack-") for entry in self.root.iterdir())

    @contextmanager
    def stage(self, letter_id: str, manifest: bytes | None) -> Iterator[Path]:
        folder = self.root / f"stage-{letter_id}"
        folder.mkdir(mode=0o700)
        try:
            if manifest is not None:
                self.write_manifest(folder, manifest)
            yield folder
        finally:
            with suppress(OSError):
                self._remove(folder)

    @staticmethod
    def write_manifest(folder: Path, manifest: bytes) -> None:
        with (folder / _MANIFEST).open("xb") as output:
            output.write(manifest)
            output.flush()
            os.fsync(output.fileno())

    def publish(self, stage: Path, letter_id: str) -> None:
        _sync_directory(stage)
        retry_busy(lambda: stage.rename(self.root / f"pack-{letter_id}"))
        _sync_directory(self.root)

    def manifest(self, letter_id: str, digest: str) -> Manifest:
        folder = self.root / f"pack-{letter_id}"
        path = folder / _MANIFEST
        try:
            if is_reparse(folder) or not _regular(path):
                raise OSError
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            return Manifest.model_validate_json(data)
        except (OSError, ValueError):
            raise PostError("Letter pack has a missing or damaged manifest", code="unavailable") from None

    def attachment(self, letter_id: str, manifest: Manifest, part_id: str) -> Attachment:
        for index, part in enumerate(manifest.parts):
            if part.part_id == part_id:
                return self.open_part(letter_id, index, part)
        raise PostError("Attachment not found", code="missing")

    def open_part(self, letter_id: str, index: int, part: Part) -> Attachment:
        folder = self.root / f"pack-{letter_id}"
        path = folder / f"part-{index}"
        try:
            if is_reparse(folder) or not _regular(path) or path.stat().st_size != part.size:
                raise OSError
            return Attachment(part, path.open("rb"))
        except OSError:
            raise PostError("Letter pack has a missing or damaged attachment", code="unavailable") from None

    def discard(self, letter_id: str) -> None:
        self._remove(self.root / f"pack-{letter_id}")

    # Removes a deleted letter's files, or remembers them for maintenance. The next start removes them too.
    def release(self, letter_id: str) -> None:
        try:
            self.discard(letter_id)
        except (OSError, PostError):
            self._held[letter_id] = None

    def retry_released(self, limit: int) -> None:
        for letter_id in list(self._held)[:limit]:
            self._held.pop(letter_id, None)
            self.release(letter_id)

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
            for path in files:
                path.unlink(missing_ok=True)
            folder.rmdir()
            _sync_directory(self.root)
