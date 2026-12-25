from pydantic import (
    Field,
    FiniteFloat,
    SecretStr,
    field_validator,
)

from legion.services.post import (
    COMMAND_PATTERN,
    Capabilities,
    Manifest,
    Mode,
    PostData,
)


class ProgramMessage(PostData):
    id: str = Field(min_length=1, max_length=256)
    topic: str | None = None
    sender: str | None = None  # Left out only for the owner. Anyone else, also unknown, makes the message information.
    forwarded: bool = False  # Text of somebody else. The message is then information.
    written_at: FiniteFloat
    answers: str | None = None
    menu: str | None = Field(default=None, pattern=f"^{COMMAND_PATTERN}$")  # The command that was chosen.
    manifest: Manifest

    @field_validator("sender")
    @classmethod
    def unknown_writer(cls, value: str | None) -> str:
        # Only a sender that is there is validated: null says that the program does not know the writer.
        return value or ""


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
    issued: float  # When the key was made. It tells whether the channel still has this key.


class TestMessage(PostData):
    __test__ = False

    topic: str | None  # None is the part outside the topics.
    mode: Mode  # The mode that the owner saw. In simple mode that part is the whole channel.
