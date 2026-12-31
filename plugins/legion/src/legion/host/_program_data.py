from pydantic import (
    Field,
    FiniteFloat,
    SecretStr,
)

import legion.services.post.channels as channels
from legion.services.post.letters import Manifest, PostData


class ProgramMessage(PostData):
    id: str = Field(min_length=1, max_length=256)
    topic: str | None = None
    sender: str | None = None  # Left out only for the owner. Anyone else, also unknown, makes the message information.
    forwarded: bool = False  # Text of somebody else. The message is then information.
    written_at: FiniteFloat
    answers: str | None = None
    edits: str | None = Field(default=None, min_length=1, max_length=256, exclude_if=lambda value: value is None)
    informational: bool = Field(default=False, exclude_if=lambda value: not value)
    menu: str | None = Field(default=None, pattern=f"^{channels.COMMAND_PATTERN}$")  # The command that was chosen.
    manifest: Manifest


class SkillMessage(ProgramMessage):
    writer: str
    place: str


class OptionEdit(PostData):
    field: str
    value: SecretStr


class NewProgram(PostData):
    name: channels.ChannelName
    mode: channels.Mode
    capabilities: channels.Capabilities


class ProgramAccess(PostData):
    # What a program needs to connect. The key is returned only when it is made.

    id: str
    address: str
    key: SecretStr
    issued: float  # When the key was made. It tells whether the channel still has this key.


class TestMessage(PostData):
    __test__ = False

    topic: str | None  # None is the part outside the topics.
    mode: channels.Mode  # The mode that the owner saw. In simple mode that part is the whole channel.


def channel_view(configs: channels.Channels, topics: channels.Topics, channel: str) -> dict[str, object]:
    config = configs.configuration(channel)
    menu = {"menu": [item.model_dump(mode="json") for item in config.shown_menu]} if config.has_menu else {}
    return {
        **menu,
        "id": config.id,
        "mode": config.mode,
        "capabilities": config.capabilities.model_dump(mode="json", by_alias=True),
        "topics": [{"id": topic.id, "name": topic.name} for topic in topics.saved_topics(channel) if config.mode == "topics" or topic.id is None],
    }


def entry_view(item: channels.Entry, manifest: Manifest | None = None) -> dict[str, object]:
    view = item.model_dump(mode="json", exclude={"command", "result", "failure", "sender_session", "at"}, exclude_none=True)
    if item.command is not None:
        view.update(item.command.model_dump(mode="json", exclude={"kind", "topic"}, exclude_none=True), command=item.command.kind)
    if manifest is not None:
        view.update(
            text=manifest.text,
            files=[{"id": part.part_id, "name": part.display_name, "type": part.type, "size": part.size, **({"voice": True} if part.voice else {})} for part in manifest.parts],
        )
    return view
