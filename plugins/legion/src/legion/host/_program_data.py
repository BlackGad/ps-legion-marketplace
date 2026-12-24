from pydantic import Field, FiniteFloat, SecretStr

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


class ProgramAccess(PostData):
    # What a program needs to connect. The key is returned only when it is made.

    id: str
    address: str
    key: SecretStr


class TestMessage(PostData):
    __test__ = False

    topics: list[str | None]  # None is the part outside the topics.
