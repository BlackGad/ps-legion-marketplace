from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from legion.services.post._error import storage_error
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._upload import Upload


@dataclass(frozen=True)
class PackManifest:
    manifest: Manifest
    data: bytes
    digest: str

    @classmethod
    def prepare(cls, manifest: Manifest) -> "PackManifest":
        manifest = manifest.model_copy(update={"parts": sorted(manifest.parts, key=lambda part: part.part_id)})
        data = manifest.model_dump_json().encode()
        return cls(manifest, data, sha256(data).hexdigest())


@dataclass(frozen=True)
class StagedPack:
    id: str
    digest: str
    folder: Path
    upload: Upload


@contextmanager
def stage_pack(files: PackFiles, prepared: PackManifest, *, downloading: bool = False) -> Iterator[StagedPack]:
    pack = uuid4().hex
    try:
        with files.stage(pack, None if downloading else prepared.data) as folder:
            upload = Upload(folder, prepared.manifest)
            try:
                yield StagedPack(pack, prepared.digest, folder, upload)
            finally:
                upload.close()
    except OSError as error:
        raise storage_error(error) from None
