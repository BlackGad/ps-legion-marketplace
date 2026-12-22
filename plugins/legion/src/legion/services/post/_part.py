import re

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
)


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
