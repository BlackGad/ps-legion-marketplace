import re
from typing import Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    model_validator,
)

from legion.services.post._part import (
    MAX_FILES,
    MAX_PACK_BYTES,
    Part,
)


_EXPLICIT = re.compile(r"""(?i)(?<![\w:/])(?:file:[/\\]|cid:(?P<target>[^\s<>()\[\]"'`]+))""")


class Manifest(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True, extra="forbid")

    text: str = Field(max_length=MAX_PACK_BYTES)
    parts: list[Part] = Field(default_factory=list, max_length=MAX_FILES)

    @model_validator(mode="after")
    def check_references(self) -> Self:
        ids = {part.part_id for part in self.parts}
        if len(ids) != len(self.parts):
            raise ValueError("Duplicate part ID in the manifest")
        for match in _EXPLICIT.finditer(self.text):
            target = match["target"]
            if target is None:
                raise ValueError("Use a web link or a cid reference to a part in the letter")
            if (part_id := target.rstrip(".,;!?")) and part_id not in ids:
                raise ValueError("Text refers to a missing or invalid part ID")
        return self

    def ordered(self) -> Self:
        copy = type(self)(text=self.text, parts=self.parts)
        copy.parts.sort(key=lambda part: part.part_id)
        return copy
