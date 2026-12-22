from pydantic import BaseModel, ConfigDict

from legion.services.post._envelope import Envelope
from legion.services.post._manifest import Manifest


class Letter(BaseModel):
    model_config = ConfigDict(frozen=True)

    envelope: Envelope
    manifest: Manifest
    parts: dict[str, bytes]
