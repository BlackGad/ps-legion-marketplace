import hashlib
import os
from pathlib import Path
from typing import BinaryIO

from legion.services.post._error import PostError
from legion.services.post._manifest import Manifest
from legion.services.post._part import Part


class Upload:
    def __init__(self, folder: Path | None, manifest: Manifest) -> None:
        self._folder = folder
        self._remaining = {part.part_id: index for index, part in enumerate(manifest.parts)}
        self._manifest = manifest
        self._part: Part | None = None
        self.downloaded: list[Part] = []
        self._stream: BinaryIO | None = None
        self._size = 0
        self._digest = hashlib.sha256()
        self.letter_id: str | None = None
        self.accepted = False
        self.reply_session: str | None = None

    def start(self, part_id: str) -> None:
        index = self._remaining.pop(part_id, None)
        if index is None or self._part is not None:
            raise PostError("Unexpected or duplicate attachment")
        self._part = self._manifest.parts[index]
        self._start(index)

    def start_download(self) -> None:
        self._start(len(self.downloaded))

    def _start(self, index: int) -> None:
        self._size = 0
        self._digest = hashlib.sha256()
        if self._folder is not None:
            self._stream = (self._folder / f"part-{index}").open("xb")

    def write(self, data: bytes) -> None:
        assert self._part is not None or self._stream is not None
        self._size += len(data)
        if self._part is not None and self._size > self._part.size:
            raise PostError("Attachment exceeds its declared size")
        self._digest.update(data)
        if self._stream is not None:
            self._stream.write(data)

    def end(self) -> None:
        assert self._part is not None
        if self._size != self._part.size or self._digest.hexdigest() != self._part.digest:
            raise PostError("Attachment does not match its size or digest")
        self._finish()
        self._part = None

    def end_download(self, name: str, media_type: str, *, voice: bool) -> None:
        self._finish()
        # Pack manifests sort by ID. Keep the order of files on disk.
        self.downloaded.append(Part(part_id=f"file-{len(self.downloaded):016d}", display_name=name, type=media_type, voice=voice, size=self._size, digest=self._digest.hexdigest()))

    def _finish(self) -> None:
        if self._stream is not None:
            self._stream.flush()
            os.fsync(self._stream.fileno())
        self.close()

    def complete(self) -> None:
        if self._part is not None or self._remaining:
            raise PostError("The letter is missing an attachment")

    def close(self) -> None:
        if self._stream is not None:
            stream, self._stream = self._stream, None
            stream.close()
