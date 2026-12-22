import hashlib
import os
import re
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
from legion.services.post._part import MAX_PACK_BYTES, Part
from legion.services.post._part_stream import PartStream


_INDEX_NAME = "index.sqlite3"
_MARKER = ".post-pack"
_MANIFEST = "manifest.json"
_FOLDER = re.compile(r"(stage|pack)-([0-9a-f]{32})")
_PART_FILE = re.compile(r"part-(?:0[0-9]|1[0-5])")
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


def _copy(part: Part, chunks: Iterable[bytes], target: Path | None) -> None:
    size = 0
    digest = hashlib.sha256()
    output = target.open("xb") if target is not None else None
    try:
        iterator = iter(chunks)
        while True:
            try:
                chunk = next(iterator)
            except StopIteration:
                break
            except Exception:
                raise PostError(f"Could not read part {part.part_id}") from None
            size += len(chunk)
            if size > part.size:
                raise PostError(f"Part {part.part_id} exceeds its declared size")
            digest.update(chunk)
            if output is not None:
                output.write(chunk)
        if size != part.size or digest.hexdigest() != part.digest:
            raise PostError(f"Part {part.part_id} does not match its size or digest")
        if output is not None:
            output.flush()
            os.fsync(output.fileno())
    finally:
        if output is not None:
            output.close()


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

    def stage(self, letter_id: str, manifest: bytes) -> Path:
        folder = self.root / f"stage-{letter_id}"
        folder.mkdir(mode=0o700)
        try:
            with (folder / _MARKER).open("xb") as marker:
                marker.write(letter_id.encode("ascii"))
                marker.flush()
                os.fsync(marker.fileno())
            with (folder / _MANIFEST).open("xb") as output:
                output.write(manifest)
                output.flush()
                os.fsync(output.fileno())
        except OSError:
            self.remove(folder)
            raise
        return folder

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
            _copy(manifest.parts[index], stream.chunks, target)
        if remaining:
            raise PostError(f"Missing part {next(iter(remaining))}")

    def publish(self, stage: Path, letter_id: str) -> None:
        _sync_directory(stage)
        stage.rename(self.root / f"pack-{letter_id}")
        _sync_directory(self.root)

    def read_manifest(self, letter_id: str, digest: str) -> Manifest:
        folder = self.root / f"pack-{letter_id}"
        path = folder / _MANIFEST
        try:
            if is_reparse(folder) or not _regular(path):
                raise OSError
            with path.open("rb") as stream:
                data = stream.read(MAX_PACK_BYTES + 1)
            if len(data) > MAX_PACK_BYTES or hashlib.sha256(data).hexdigest() != digest:
                raise ValueError
            return Manifest.model_validate_json(data)
        except (OSError, ValueError):
            raise PostError("Letter pack has a missing or damaged manifest") from None

    def read_parts(self, letter_id: str, manifest: Manifest, *, collect: bool) -> dict[str, bytes]:
        folder = self.root / f"pack-{letter_id}"
        parts: dict[str, bytes] = {}
        for index, part in enumerate(manifest.parts):
            path = folder / f"part-{index:02}"
            try:
                if not _regular(path) or path.stat().st_size != part.size:
                    raise OSError
                digest = hashlib.sha256()
                size = 0
                content = bytearray()
                with path.open("rb") as stream:
                    while chunk := stream.read(_BLOCK):
                        size += len(chunk)
                        if size > part.size:
                            raise OSError
                        digest.update(chunk)
                        if collect:
                            content.extend(chunk)
                if size != part.size or digest.hexdigest() != part.digest:
                    raise OSError
                if collect:
                    parts[part.part_id] = bytes(content)
            except OSError:
                raise PostError(f"Letter pack has a missing or damaged part {part.part_id}") from None
        return parts

    def recover(self, referenced: set[str]) -> None:
        for entry in self.root.iterdir():
            match = _FOLDER.fullmatch(entry.name)
            if match and (match[1] == "stage" or match[2] not in referenced):
                self.remove(entry)

    def discard(self, letter_id: str) -> None:
        self.remove(self.root / f"pack-{letter_id}")

    def remove(self, folder: Path) -> None:
        match = _FOLDER.fullmatch(folder.name)
        if match is None or is_reparse(folder) or not folder.is_dir():
            return
        marker = folder / _MARKER
        try:
            if not _regular(marker):
                return
            with marker.open("rb") as stream:
                if stream.read(33) != match[2].encode("ascii"):
                    return
        except FileNotFoundError:
            return
        files = [path for path in folder.iterdir() if path != marker]
        if any((path.name != _MANIFEST and not _PART_FILE.fullmatch(path.name)) or not _regular(path) for path in files):
            return
        for path in files:
            path.unlink()
        marker.unlink()
        folder.rmdir()
