import os
from collections.abc import Iterable, Iterator
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from legion.services.post._error import PostError
from legion.services.post._part import PART_ID, Part


class PartStream(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)

    part_id: str = Field(pattern=rf"^{PART_ID}$")
    chunks: Iterable[bytes]

    def receive(self, part: Part, target: Path) -> None:
        with target.open("xb") as output:
            for chunk in part.checked_chunks(self._read()):
                output.write(chunk)
            output.flush()
            os.fsync(output.fileno())

    def _read(self) -> Iterator[bytes]:
        try:
            yield from self.chunks
        except Exception:
            raise PostError(f"Could not read part {self.part_id}") from None
