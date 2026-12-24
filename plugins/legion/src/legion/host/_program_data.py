from pydantic import Field, FiniteFloat

from legion.services.post import (
    Capabilities,
    Manifest,
    Mode,
    PostData,
)


class ProgramMessage(PostData):
    id: str = Field(min_length=1, max_length=256)
    topic: str | None = None
    sender: str | None = None  # Anyone but the owner, also with a blank name. The message is then information.
    forwarded: bool = False  # Text of somebody else. The message is then information.
    written_at: FiniteFloat
    answers: str | None = None
    manifest: Manifest


class ProgramSettings(PostData):
    name: str | None = None
    mode: Mode | None = None
    capabilities: Capabilities | None = None


class NewProgram(PostData):
    id: str = Field(pattern=r"^[a-z0-9-]+$", max_length=128)
    name: str | None = None
    mode: Mode
    capabilities: Capabilities
