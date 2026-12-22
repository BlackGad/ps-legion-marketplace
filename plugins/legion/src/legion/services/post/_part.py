import hashlib
import re
from collections.abc import Iterable, Iterator

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)

from legion.services.post._error import PostError


PART_ID = r"[A-Za-z0-9_-]{1,64}"
MAX_FILES = 16
MAX_PACK_BYTES = 64 * 1024**2


class Part(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)

    part_id: str = Field(pattern=rf"^{PART_ID}$")
    display_name: str = Field(min_length=1, max_length=255)
    size: int = Field(ge=0, le=MAX_PACK_BYTES)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("display_name")
    @classmethod
    def plain_name(cls, name: str) -> str:
        if name in (".", "..") or not name.strip() or re.search(r"[/\\:\x00-\x1f\x7f]", name):
            raise ValueError("Use a display name without path components or control characters")
        return name

    def checked_chunks(self, chunks: Iterable[bytes]) -> Iterator[bytes]:
        size = 0
        digest = hashlib.sha256()
        for chunk in chunks:
            size += len(chunk)
            if size > self.size:
                raise PostError(f"Part {self.part_id} exceeds its declared size")
            digest.update(chunk)
            yield chunk
        if size != self.size or digest.hexdigest() != self.digest:
            raise PostError(f"Part {self.part_id} does not match its size or digest")
