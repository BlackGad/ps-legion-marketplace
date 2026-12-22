from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict, Field

from legion.services.post._part import PART_ID


class PartStream(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)

    part_id: str = Field(pattern=rf"^{PART_ID}$")
    chunks: Iterable[bytes]
