import hashlib
import os
import stat
from collections.abc import Iterable
from pathlib import Path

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
from legion.services.post._part import MAX_PACK_BYTES
from legion.services.post._part_stream import PartStream


_INDEX_NAME = "index.sqlite3"
_MANIFEST = "manifest.json"
_BLOCK = 128 * 1024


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
            raise PostError("Post storage path contains a link")
        self.root = resolve_directory(lexical)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if os.name != "nt":
            info = self.root.stat()
            if info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise PostError("Post storage must be private to its owner")

    def index(self) -> Path:
        database = self.root / _INDEX_NAME
        for name in (_INDEX_NAME, f"{_INDEX_NAME}-journal", f"{_INDEX_NAME}-wal", f"{_INDEX_NAME}-shm"):
            file = self.root / name
            try:
                if not _regular(file):
                    raise PostError("Post index has an unsafe file")
                if file != database and not database.exists():
                    raise PostError("Post index is missing beside its side files")
            except FileNotFoundError:
                pass
        if not database.exists() and any(entry.name.startswith("pack-") for entry in self.root.iterdir()):
            raise PostError("Post index is missing beside stored packs")
        return database

    def staging_path(self, letter_id: str) -> Path:
        folder = self.root / f"stage-{letter_id}"
        if folder.exists(follow_symlinks=False) or (self.root / f"pack-{letter_id}").exists(follow_symlinks=False):
            raise PostError("Post letter folder already exists")
        return folder

    def stage(self, folder: Path, manifest: bytes) -> None:
        folder.mkdir(mode=0o700)
        with (folder / _MANIFEST).open("xb") as output:
            output.write(manifest)
            output.flush()
            os.fsync(output.fileno())

    def receive(self, manifest: Manifest, streams: Iterable[PartStream], folder: Path | None) -> None:
        remaining = {part.part_id: index for index, part in enumerate(manifest.parts)}
        try:
            iterator = iter(streams)
        except Exception:
            raise PostError("Could not read the pack streams") from None
        while True:
            try:
                stream = next(iterator)
            except StopIteration:
                break
            except Exception:
                raise PostError("Could not read the next part stream") from None
            index = remaining.pop(stream.part_id, None)
            if index is None:
                raise PostError(f"Unexpected or duplicate part {stream.part_id}")
            target = folder / f"part-{index:02}" if folder is not None else None
            stream.receive(manifest.parts[index], target)
        if remaining:
            raise PostError(f"Missing part {next(iter(remaining))}")

    def publish(self, stage: Path, letter_id: str) -> None:
        try:
            _sync_directory(stage)
            stage.rename(self.root / f"pack-{letter_id}")
            _sync_directory(self.root)
        except OSError:
            raise PostError("Could not publish the letter pack", code="unavailable") from None

    def read_manifest(self, letter_id: str, digest: str) -> Manifest:
        folder = self.root / f"pack-{letter_id}"
        try:
            if is_reparse(folder):
                raise OSError
            return self._read_manifest(folder / _MANIFEST, digest)
        except (OSError, ValueError):
            raise PostError("Letter pack has a missing or damaged manifest") from None

    @staticmethod
    def _read_manifest(path: Path, digest: str | None = None) -> Manifest:
        if not _regular(path):
            raise ValueError
        with path.open("rb") as stream:
            data = stream.read(MAX_PACK_BYTES + 1)
        if len(data) > MAX_PACK_BYTES or (digest is not None and hashlib.sha256(data).hexdigest() != digest):
            raise ValueError
        return Manifest.model_validate_json(data)

    def read_parts(self, letter_id: str, manifest: Manifest, *, collect: bool) -> dict[str, bytes]:
        folder = self.root / f"pack-{letter_id}"
        parts: dict[str, bytes] = {}
        for index, part in enumerate(manifest.parts):
            path = folder / f"part-{index:02}"
            try:
                if not _regular(path) or path.stat().st_size != part.size:
                    raise OSError
                content = bytearray()
                with path.open("rb") as stream:
                    for chunk in part.checked_chunks(iter(lambda: stream.read(_BLOCK), b"")):
                        if collect:
                            content.extend(chunk)
                if collect:
                    parts[part.part_id] = bytes(content)
            except (OSError, PostError):
                raise PostError(f"Letter pack has a missing or damaged part {part.part_id}") from None
        return parts

    def discard_incoming(self, letter_id: str, part_count: int) -> None:
        for prefix in ("stage", "pack"):
            self._remove(self.root / f"{prefix}-{letter_id}", part_count)

    def discard(self, letter_id: str) -> None:
        folder = self.root / f"pack-{letter_id}"
        if is_reparse(folder):
            return
        try:
            manifest = self._read_manifest(folder / _MANIFEST)
        except (FileNotFoundError, NotADirectoryError, ValueError):
            return
        self._remove(folder, len(manifest.parts))

    def _remove(self, folder: Path, part_count: int) -> None:
        try:
            info = folder.lstat()
        except FileNotFoundError:
            return
        if is_reparse_stat(info) or not stat.S_ISDIR(info.st_mode):
            return
        expected = {_MANIFEST, *(f"part-{index:02}" for index in range(part_count))}
        files = list(folder.iterdir())
        if any(path.name not in expected or not _regular(path) for path in files):
            return
        for path in files:
            path.unlink()
        folder.rmdir()
        _sync_directory(self.root)
