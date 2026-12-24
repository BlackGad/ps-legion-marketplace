import hashlib
import re
from collections.abc import Iterable, Iterator

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    field_validator,
    model_serializer,
)

from legion.services.post._error import PostError


PART_ID = r"[A-Za-z0-9_-]{1,64}"
_DEFAULT_TYPE = "application/octet-stream"


class Part(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)

    part_id: str = Field(pattern=rf"^{PART_ID}$")
    display_name: str
    size: int = Field(ge=0)
    type: str = _DEFAULT_TYPE
    voice: bool = False
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_serializer(mode="wrap")
    def serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, object]:
        data = handler(self)
        if self.type == _DEFAULT_TYPE:
            data.pop("type", None)
        if not self.voice:
            data.pop("voice", None)
        return data

    @field_validator("display_name")
    @classmethod
    def plain_name(cls, name: str) -> str:
        return re.sub(r"[/\\:\x00-\x1f\x7f-\x9f]", "_", name)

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
