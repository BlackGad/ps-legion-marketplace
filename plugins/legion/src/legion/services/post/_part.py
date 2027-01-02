import hashlib
import re
from pathlib import Path
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Annotated, BinaryIO

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

from legion.services.post._error import PostError

PART_ID = r"[A-Za-z0-9_-]{1,64}"
PartId = Annotated[str, Field(pattern=rf"^{PART_ID}$")]


def flat_name(name: str) -> str:
    return re.sub(r"[/\\:\x00-\x1f\x7f-\x9f]", "_", name)


class Part(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)

    part_id: PartId
    display_name: str
    size: int = Field(ge=0)
    type: str = "application/octet-stream"
    voice: bool = False
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("display_name")
    @classmethod
    def clean_name(cls, name: str) -> str:
        parts = name.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            return flat_name(name)
        return "/".join(flat_name(part) for part in parts)

    @property
    def file_name(self) -> str:
        name = self.display_name.rsplit("/", 1)[-1]
        # Keep the manifest's display name for upload receipts.
        return "attachment" if name in {".", ".."} else name

    def checked_chunks(self, chunks: Iterable[bytes]) -> Iterator[bytes]:
        size = 0
        digest = hashlib.sha256()
        for chunk in chunks:
            size += len(chunk)
            if size > self.size:
                raise PostError("Attachment exceeds its declared size")
            digest.update(chunk)
            if size == self.size and digest.hexdigest() != self.digest:
                raise PostError("Attachment does not match its size or digest")
            yield chunk
        if size != self.size or digest.hexdigest() != self.digest:
            raise PostError("Attachment does not match its size or digest")


@dataclass(frozen=True)
class Attachment:
    part: Part
    stream: BinaryIO
    path: Path
