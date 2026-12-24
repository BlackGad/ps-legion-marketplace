import hashlib
import os
import stat
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

from legion.core._home import (
    full_path,
    is_reparse,
    is_reparse_stat,
    owner_path_safe,
    resolve_directory,
)
from legion.core._service_contract import SERVICE_FOLDER
from legion.services.post._error import PostError
from legion.services.post._manifest import Manifest


_INDEX_NAME = "index.sqlite3"
_MANIFEST = "manifest.json"
_BLOCK_BYTES = 128 * 1024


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
        lexical = full_path(home) / SERVICE_FOLDER / "post"
        if not owner_path_safe(lexical, Path(lexical.anchor)):
            raise PostError("Post storage path contains a link", code="unavailable")
        self.root = resolve_directory(lexical)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            info = self.root.stat()
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PostError("Post storage must be private to its owner", code="unavailable")

    def index(self) -> Path:
        database = self.root / _INDEX_NAME
        for name in (_INDEX_NAME, f"{_INDEX_NAME}-journal", f"{_INDEX_NAME}-wal", f"{_INDEX_NAME}-shm"):
            file = self.root / name
            with suppress(FileNotFoundError):
                if not _regular(file):
                    raise PostError("Post index has an unsafe file", code="unavailable")
                if file != database and not database.exists():
                    raise PostError("Post index is missing beside its side files", code="unavailable")
        if not database.exists() and any(entry.name.startswith("pack-") for entry in self.root.iterdir()):
            raise PostError("Post index is missing beside stored packs", code="unavailable")
        return database

    def staging_path(self, letter_id: str) -> Path:
        folder = self.root / f"stage-{letter_id}"
        if folder.exists(follow_symlinks=False) or (self.root / f"pack-{letter_id}").exists(follow_symlinks=False):
            raise PostError("Post could not allocate a letter folder", code="unavailable")
        return folder

    def stage(self, folder: Path, manifest: bytes) -> None:
        folder.mkdir(mode=0o700)
        with (folder / _MANIFEST).open("xb") as output:
            output.write(manifest)
            output.flush()
            os.fsync(output.fileno())

    def publish(self, stage: Path, letter_id: str) -> None:
        _sync_directory(stage)
        stage.rename(self.root / f"pack-{letter_id}")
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

    def attachment(self, letter_id: str, manifest: Manifest, part_id: str) -> BinaryIO:
        folder = self.root / f"pack-{letter_id}"
        for index, part in enumerate(manifest.parts):
            if part.part_id == part_id:
                path = folder / f"part-{index}"
                break
        else:
            raise PostError("Attachment not found", code="missing")

        try:
            if is_reparse(folder) or not _regular(path) or path.stat().st_size != part.size:
                raise OSError
            stream = path.open("rb")
            try:
                for _ in part.checked_chunks(iter(lambda: stream.read(_BLOCK_BYTES), b"")):
                    pass
                stream.seek(0)
                return stream
            except BaseException:
                stream.close()
                raise
        except (OSError, PostError):
            raise PostError("Letter pack has a missing or damaged attachment", code="unavailable") from None

    def discard(self, letter_id: str, part_count: int, *, incoming: bool = False) -> None:
        if incoming:
            self._remove(self.root / f"stage-{letter_id}", part_count)
        self._remove(self.root / f"pack-{letter_id}", part_count)

    def _remove(self, folder: Path, part_count: int) -> None:
        with suppress(FileNotFoundError):
            info = folder.lstat()
            if is_reparse_stat(info) or not stat.S_ISDIR(info.st_mode):
                return
            expected = {_MANIFEST, *(f"part-{index}" for index in range(part_count))}
            files = list(folder.iterdir())
            for path in files:
                if path.name not in expected:
                    return
                with suppress(FileNotFoundError):
                    if not _regular(path):
                        return
            for path in files:
                path.unlink(missing_ok=True)
            folder.rmdir()
            _sync_directory(self.root)
