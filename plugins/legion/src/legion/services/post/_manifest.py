from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from legion.services.post._clean_text import printable
from legion.services.post._part import Part

BLOCK_BYTES = 128 * 1024
METADATA_LIMIT = 64 * 1024**2


def first_line_preview(text: str) -> str:
    first = text[:120].splitlines()
    return printable(first[0]).strip() if first else ""


class Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True, extra="forbid")

    text: str
    parts: list[Part] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_parts(self) -> Self:
        ids = {part.part_id for part in self.parts}
        if len(ids) != len(self.parts):
            raise ValueError("Duplicate part ID in the manifest")
        return self

    @property
    def first_line(self) -> str:
        if not self.text.strip():
            return "(files only)"
        return first_line_preview(self.text)

    @property
    def size(self) -> int:
        return len(self.text.encode()) + sum(part.size for part in self.parts)
