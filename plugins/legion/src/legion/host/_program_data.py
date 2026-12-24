from pydantic import Field, FiniteFloat

from legion.services.post import Capabilities, Manifest
from legion.services.post._topic_data import Mode, PostData


class ProgramMessage(PostData):
    id: str = Field(min_length=1, max_length=256)
    topic: str | None = None
    sender: str | None = None
    forwarded: bool = False
    written_at: FiniteFloat
    answers: str | None = None
    manifest: Manifest


class ProgramSettings(PostData):
    name: str
    mode: Mode
    capabilities: Capabilities


class NewProgram(ProgramSettings):
    id: str = Field(pattern=r"^[a-z0-9-]+$", max_length=128)
