from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
)


class Described(BaseModel):
    model_config = ConfigDict(extra="forbid")


# What the dashboard page sends.


class FileQuery(Described):
    place: str = Field(description="Address of the file, as the view lists it.", examples=["my-project/documents/docs/guide.md"])


class BoxQuery(Described):
    page: str = Field(description="One-use ticket from /dashboard/file or /dashboard/diagram. It works once, for 30 seconds.", examples=["dt-<64 hex characters>"])


class PinBody(Described):
    place: str = Field(description="Address of the artifact, without a file name.", examples=["my-project/artifacts/release-notes"])
    pinned: bool = Field(strict=True, description="true puts the star on, false takes it off.", examples=[True])


class AnswerBody(Described):
    need: str = Field(min_length=1, description="ID of the question, from data.needs in the view.", examples=["river:0123456789ab"])
    answer: int = Field(ge=0, le=3, strict=True, description="Number of the answer button, counted from 0.", examples=[0])
    confirmed: AwareDatetime = Field(description="The confirmed time of the question as you saw it, with its time zone.", examples=["2026-05-04T10:15:00+00:00"])


# What the service answers.


class ErrorBody(Described):
    code: str = Field(description="Short fixed word for the kind of error. Decide by this and by the status.", examples=["invalid"])
    detail: str = Field(description="One sentence for a person. The words can change.", examples=["Send the fields that this address describes."])


class Ticket(Described):
    box: str = Field(description="One-use ticket. Open /dashboard/box?page=<ticket> within 30 seconds.", examples=["dt-<64 hex characters>"])


class FileText(Described):
    parts: list[JsonValue] = Field(description="The text, cut into pieces that the page draws: plain text, headings, lists, code and links.", examples=[[{"kind": "text", "text": "Release notes"}]])


class TokenShown(Described):
    name: str = Field(description="The name you gave the token.", examples=["Tablet"])
    right: Literal["read", "read and answer"] = Field(description="What the token can do.", examples=["read"])


class View(Described):
    ok: bool = Field(description="Always true in a 200 answer.", examples=[True])
    data: dict[str, JsonValue] = Field(
        description=(
            "What Legion knows now. Keys: read_at (time of this reading), guardians, projects, letters, needs (questions for the owner), runs, problems "
            "(parts that could not be read), and project when place names one project. A key with no value can be absent."
        ),
        examples=[{"read_at": "2026-05-04T10:15:00+00:00", "guardians": [], "projects": [], "needs": [], "problems": []}],
    )
    display: dict[str, JsonValue] = Field(
        description=(
            "The same facts made ready for drawing. Keys include known, work, roles, guardian_repairs, quiet, overview and answers (the sent answer of each question, "
            "or null while letters are stopped). artifacts, documents, project and history appear when place names such a page. Their inner form follows the page and can change."
        ),
        examples=[{"known": True, "work": {}, "answers": {}}],
    )
    warnings: list[str] = Field(default=[], description="Things to tell the owner about this reading. Absent when there are none.", examples=[["A run could not be read."]])
    token: TokenShown | None = Field(default=None, description="Which token asked. Absent when the page on the Legion computer asked.", examples=[{"name": "Tablet", "right": "read"}])


class Topic(Described):
    id: str | None = Field(description="Name the topic with this in a letter. null is the part outside the topics.", examples=["t7"])
    name: str = Field(description="The name the owner sees.", examples=["releases"])


class ChannelCapabilities(Described):
    to_legion: list[str] = Field(alias="toLegion", description="What your program may bring: text, files, menu, emojis.", examples=[["text", "files"]])
    from_legion: list[str] = Field(alias="fromLegion", description="What Legion sends to your program: text, files, emojis.", examples=[["text"]])
    modes: list[str] = Field(description="The modes the channel can use: simple, topics.", examples=[["simple"]])


class MenuCommand(Described):
    name: str = Field(description="The command to show to the user.", examples=["status"])
    text: str = Field(description="What the command does.", examples=["Show what is running"])


class ChannelState(Described):
    id: str = Field(description="ID of your channel.", examples=["quill"])
    mode: Literal["simple", "topics"] = Field(description="In simple mode a letter names no topic. In topics mode it names one.", examples=["simple"])
    capabilities: ChannelCapabilities = Field(description="What may pass in each direction.", examples=[{"toLegion": ["text"], "fromLegion": ["text"], "modes": ["simple"]}])
    topics: list[Topic] = Field(description="The topics of the channel.", examples=[[{"id": "t7", "name": "releases"}]])
    menu: list[MenuCommand] | None = Field(default=None, description="Commands to show. Present only when the channel has a menu.", examples=[[{"name": "status", "text": "Show what is running"}]])


class EntryFile(Described):
    id: str = Field(description="Part of the file address.", examples=["f1"])
    name: str = Field(description="File name.", examples=["page.png"])
    type: str = Field(description="Media type.", examples=["image/png"])
    size: int = Field(description="Size in bytes.", examples=[48211])
    voice: bool = Field(default=False, description="Present and true for a recorded voice message.", examples=[True])


class Entry(Described):
    id: str = Field(description="ID of the entry. Use it to fetch it and to report the result.", examples=["e43"])
    kind: Literal["message", "command", "reaction"] = Field(description="A message to deliver, a change of the owner to apply, or an emoji to put on a message.", examples=["message"])
    topic: str | None = Field(default=None, description="Topic it belongs to. Absent for the part outside the topics.", examples=["t7"])
    provider_topic: str | None = Field(default=None, description="Your own ID of that topic, when you reported one.", examples=["thread-12"])
    message: str | None = Field(default=None, description="Your ID of the message that a reply or emoji belongs to.", examples=["m812"])
    emoji: str | None = Field(default=None, description="The emoji of a reaction.", examples=["👀"])
    command: str | None = Field(default=None, description="For a command: mode_update, topic_add, topic_update, topic_delete or menu_update.", examples=["topic_update"])
    name: str | None = Field(default=None, description="For a command: the new topic name.", examples=["releases"])
    mode: str | None = Field(default=None, description="For a command: the new mode.", examples=["topics"])
    items: list[MenuCommand] | None = Field(default=None, description="For menu_update: the commands to show now.", examples=[[{"name": "status", "text": "Show what is running"}]])
    text: str | None = Field(default=None, description="Text of a message. Only in the single-entry answer.", examples=["The new page is ready."])
    files: list[EntryFile] | None = Field(
        default=None, description="Files of a message. Only in the single-entry answer.", examples=[[{"id": "f1", "name": "page.png", "type": "image/png", "size": 48211}]]
    )
