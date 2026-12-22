import os
from collections.abc import Iterable, Iterator
from contextlib import nullcontext
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from legion.services.post._error import PostError
from legion.services.post._part import PART_ID, Part


class PartStream(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True)

    part_id: str = Field(pattern=rf"^{PART_ID}$")
    chunks: Iterable[bytes]

    def receive(self, part: Part, target: Path | None) -> None:
        with target.open("xb") if target is not None else nullcontext() as output:
            for chunk in part.checked_chunks(self._read()):
                if output is not None:
                    output.write(chunk)
            if output is not None:
                output.flush()
                os.fsync(output.fileno())

    def _read(self) -> Iterator[bytes]:
        try:
            yield from self.chunks
        except Exception:
            raise PostError(f"Could not read part {self.part_id}") from None
