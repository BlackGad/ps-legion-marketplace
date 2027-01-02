from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
)

from legion.services.post.letters import REVISION_PATTERN, GuardianName, LetterId

# One invented project with one artifact, one file of it and one question. The examples of view, file, pin and answer use them.
SAMPLE_PROJECT = "my-project-0123456789ab"
SAMPLE_ARTIFACT = f"{SAMPLE_PROJECT}/artifacts/20260501-100200-a001"
SAMPLE_FILE = f"{SAMPLE_ARTIFACT}/notes.md"
SAMPLE_PARTS = [["h4", None, "Release notes"]]
# Example values of the program addresses.
SAMPLE_ENTRY = "e43"
SAMPLE_SENT = "m812"
SAMPLE_PART = "f1"
SAMPLE_ENTRY_FILE = {"id": SAMPLE_PART, "name": "page.png", "type": "image/png", "size": 48211}
SAMPLE_TIME = "2026-05-04T10:15:00+00:00"
SAMPLE_NEED = {
    "id": "1a2b:0123456789ab",
    "session": "1a2b",
    "guardian": "river",
    "project": SAMPLE_PROJECT,
    "text": "Merge the form",
    "details": "The tests pass.",
    "confirmed": SAMPLE_TIME,
    "chat_closed": False,
    "older": False,
    "answers": ["Done", "Not now"],
}
SAMPLE_LETTER_TEXT = "Which card brands do we accept?"
SAMPLE_LETTER = {
    "id": "0123456789abcdef0123456789abcdef",
    "project": SAMPLE_PROJECT,
    "sender": "Alex",
    "saved_at": 1777000000.0,
    "reason": "Waiting 2 days",
    "first_line": SAMPLE_LETTER_TEXT,
}
SAMPLE_ARTIFACT_FILE = {"name": "notes.md", "address": SAMPLE_FILE, "size": 15, "sizeText": "15 B", "kind": "markdown"}
SAMPLE_ARTIFACT_ROW = {"address": SAMPLE_ARTIFACT, "title": "Release notes", "pinned": False, "files": [SAMPLE_ARTIFACT_FILE]}
SAMPLE_DOCUMENT_FILE = {"name": "guide.md", "address": f"{SAMPLE_PROJECT}/documents/docs/guide.md", "sizeText": "2 kB", "kind": "markdown"}
SAMPLE_DOCUMENT_ROW = {"title": "docs", "files": [SAMPLE_DOCUMENT_FILE]}
SAMPLE_DATA = {"read_at": SAMPLE_TIME, "projects": [{"id": SAMPLE_PROJECT, "name": "my-project"}], "needs": [SAMPLE_NEED], "letters": [SAMPLE_LETTER]}
SAMPLE_DISPLAY = {"answers": {}, "artifacts": {"owner": SAMPLE_PROJECT, "rows": [SAMPLE_ARTIFACT_ROW]}}


class Described(BaseModel):
    model_config = ConfigDict(extra="forbid")


# A part of an answer that also holds values for the page's own drawing.
class Drawn(BaseModel):
    model_config = ConfigDict(extra="allow")


# What the dashboard page sends.


class FileQuery(Described):
    place: str = Field(description="Address of the file, as the view lists it.", examples=[SAMPLE_FILE])
    download: bool = Field(default=False, description="Download the original file as an attachment, up to 100 MiB.", examples=[True])


class BoxQuery(Described):
    page: str = Field(description="One-use ticket from /dashboard/file or /dashboard/diagram. It works once, for 30 seconds.", examples=["dt-<64 hex characters>"])


class LetterQuery(Described):
    id: str = Field(description="ID of a retained letter, from the Inbox or Letters page.", examples=[SAMPLE_LETTER["id"]])


class LetterChange(Described):
    id: LetterId = Field(description="ID of the letter, from the Letters row without its letter: prefix.", examples=[SAMPLE_LETTER["id"]])
    revision: str = Field(pattern=REVISION_PATTERN, description="Revision from the same Letters row.", examples=["0123456789abcdef"])
    action: Literal["give", "put_back", "delete"] = Field(description="What to do to the letter.", examples=["delete"])
    guardian: GuardianName | None = Field(default=None, description="Guardian ID for Give.", examples=["river"])


class LetterChangeResult(Described):
    detail: str = Field(description="What was done to the letter, in words for the owner.", examples=["Deleted"])


class KeptArtifact(Described):
    address: str = Field(description="Dashboard address of the artifact made from the letter.", examples=[SAMPLE_ARTIFACT])


class LetterKeep(KeptArtifact):
    where: str = Field(description="Where the artifact stays, in words for the letter preview.", examples=["in the project shop"])
    saved: bool = Field(description="Whether the artifact is already available.", examples=[True])


class PinBody(Described):
    place: str = Field(description="Address of the artifact: the `address` of a row in display.artifacts.rows of the view.", examples=[SAMPLE_ARTIFACT])
    pinned: bool = Field(strict=True, description="true puts the star on, false takes it off.", examples=[True])


def _written_time(value: object) -> datetime:
    # Pydantic would also take a number of seconds, also one written as text. This reading takes neither.
    return datetime.fromisoformat(str(value))


class AnswerBody(Described):
    need: str = Field(min_length=1, description="ID of the question, from data.needs in the view.", examples=[SAMPLE_NEED["id"]])
    answer: int = Field(ge=0, le=3, strict=True, description="Number of the answer button, counted from 0.", examples=[0])
    confirmed: Annotated[AwareDatetime, BeforeValidator(_written_time, json_schema_input_type=str)] = Field(
        description="The confirmed time of the question as you saw it: text with its time zone.", examples=[SAMPLE_TIME], json_schema_extra={"format": "date-time"}
    )


# What the service answers.


class ErrorBody(Described):
    code: str = Field(description="Short fixed word for the kind of error. Decide by this and by the status.", examples=["invalid"])
    detail: str = Field(description="One sentence for a person. The words can change.", examples=["Send the fields that this address describes."])


class Ticket(Described):
    scripts: bool | None = Field(default=None, description="False for an HTML file whose scripts are disabled.", examples=[False])
    box: str = Field(description="One-use ticket. Open `/dashboard/box?page=<ticket>` within 30 seconds.", examples=["dt-<64 hex characters>"])


class FileText(Described):
    parts: list[JsonValue] = Field(
        description=(
            "The text, cut into pieces. A piece is a string, or a list [tag, attribute, ...children]: an HTML tag name such as h4, p, li, pre, code or a; "
            "one attribute or null (the address of a link, the language mermaid, the color of a code word); then the children, each a piece again."
        ),
        examples=[SAMPLE_PARTS],
    )


class TokenShown(Described):
    name: str = Field(description="The name you gave the token.", examples=["Tablet"])
    right: Literal["read", "read and answer"] = Field(description="What the token can do.", examples=["read"])


class Need(Described):
    id: str = Field(description="Send this to /dashboard/answer as need.", examples=[SAMPLE_NEED["id"]])
    session: str = Field(description="The conversation that asks.", examples=["1a2b"])
    guardian: str = Field(description="The Guardian that asks.", examples=["river"])
    project: str | None = Field(default=None, description="ID of the project it is about, when known.", examples=[SAMPLE_PROJECT])
    text: str = Field(description="The question.", examples=[SAMPLE_NEED["text"]])
    details: str = Field(description="More words about it. Can be empty.", examples=[SAMPLE_NEED["details"]])
    link: str | None = Field(default=None, description="An address to open, when the question has one.", examples=["https://example.com/review/12"])
    confirmed: AwareDatetime = Field(description="When the question was last saved. Send it back with an answer.", examples=[SAMPLE_TIME])
    chat_closed: bool = Field(description="true when the conversation is closed.", examples=[False])
    older: bool = Field(description="true when not confirmed for a long time.", examples=[False])
    answers: list[str] = Field(description="The answer buttons, possibly none. Send the number of one, counted from 0.", examples=[SAMPLE_NEED["answers"]])


class Letter(Described):
    id: str = Field(description="ID of the letter.", examples=[SAMPLE_LETTER["id"]])
    project: str | None = Field(default=None, description="ID of the project it is for, if it is for one.", examples=[SAMPLE_PROJECT])
    guardian: str | None = Field(default=None, description="Guardian it is for, if it is for one.", examples=["river"])
    sender: str = Field(description="Who sent it.", examples=["Alex"])
    saved_at: float = Field(description="When it arrived, in seconds since 1970.", examples=[SAMPLE_LETTER["saved_at"]])
    reason: str = Field(description="Why it is shown, in words.", examples=["Waiting 2 days"])
    first_line: str = Field(description="The first line of the text, or (files only).", examples=[SAMPLE_LETTER_TEXT])


class Project(Drawn):
    id: str = Field(description="ID of the project. Use it in place.", examples=[SAMPLE_PROJECT])
    name: str = Field(description="Name of the project.", examples=["my-project"])


class ViewData(Drawn):
    # Only what a developer needs has fields. The rest follows the page.
    read_at: AwareDatetime = Field(description="Time of this reading.", examples=[SAMPLE_TIME])
    projects: list[Project] = Field(description="The projects.", examples=[[{"id": SAMPLE_PROJECT, "name": "my-project"}]])
    needs: list[Need] = Field(description="Questions for the owner.", examples=[[SAMPLE_NEED]])
    letters: list[Letter] | None = Field(default=None, description="Letters that need the owner. Absent when they cannot be read.", examples=[[SAMPLE_LETTER]])


class SentAnswer(Described):
    answer: str = Field(description="The words of the sent answer.", examples=["Done"])
    state: str = Field(description="State of the letter that carries it: new, taken or done.", examples=["new"])


class FileRow(Drawn):
    name: str = Field(description="File name.", examples=["notes.md"])
    address: str = Field(description="Give this to /dashboard/file as place.", examples=[SAMPLE_FILE])
    size_text: str = Field(alias="sizeText", description="Size in words.", examples=["15 B"])
    kind: str = Field(description="What sort of file it is: text, markdown, picture, svg, page, sound or video.", examples=["markdown"])


class LetterText(Described):
    keep: LetterKeep | None = Field(
        default=None,
        description="Artifact action for a letter with files and an available home.",
        examples=[{"address": SAMPLE_ARTIFACT, "where": "in the project shop", "saved": True}],
    )
    text: str = Field(description="The whole text. Empty for a letter with files only.", examples=[SAMPLE_LETTER_TEXT])
    files: list[FileRow] = Field(description="Files in this letter, with their dashboard addresses.", examples=[[]])


class ArtifactRow(Drawn):
    address: str = Field(description="Address of the artifact. /dashboard/pin takes it as place.", examples=[SAMPLE_ARTIFACT])
    title: str = Field(description="Title of the artifact.", examples=["Release notes"])
    pinned: bool = Field(description="true when it has the star.", examples=[False])
    files: list[FileRow] = Field(default=[], description="Its files.", examples=[[SAMPLE_ARTIFACT_FILE]])


class ArtifactShelf(Drawn):
    owner: str = Field(description="Project or Guardian whose artifacts these are.", examples=[SAMPLE_PROJECT])
    rows: list[ArtifactRow] = Field(default=[], description="The artifacts. Absent when there are none.", examples=[[SAMPLE_ARTIFACT_ROW]])


class DocumentRow(Drawn):
    title: str = Field(description="Name of a document file or folder.", examples=["docs"])
    files: list[FileRow] = Field(description="Its files.", examples=[[SAMPLE_DOCUMENT_FILE]])


class DocumentShelf(Drawn):
    rows: list[DocumentRow] = Field(default=[], description="The documents. Absent when there are none.", examples=[[SAMPLE_DOCUMENT_ROW]])


class LetterRow(Drawn):
    id: str = Field(description="Letter ID with the letter: prefix used by the dashboard.", examples=[f"letter:{SAMPLE_LETTER['id']}"])
    revision: str = Field(description="Revision to send unchanged when asking to give, put back or delete this letter.", examples=["0123456789abcdef"])


class LetterShelf(Drawn):
    rows: list[LetterRow] = Field(default=[], description="The retained letters in the dashboard list.", examples=[[{"id": f"letter:{SAMPLE_LETTER['id']}", "revision": "0123456789abcdef"}]])


class ViewDisplay(Drawn):
    answers: dict[str, SentAnswer] | None = Field(
        description="The sent answer of each answered question, by question ID. null while letters are stopped.", examples=[{SAMPLE_NEED["id"]: {"answer": "Done", "state": "new"}}]
    )
    artifacts: ArtifactShelf | None = Field(default=None, description="Present when place names a project or its artifacts.", examples=[{"owner": SAMPLE_PROJECT, "rows": [SAMPLE_ARTIFACT_ROW]}])
    documents: DocumentShelf | None = Field(default=None, description="Present when place names the documents of a project.", examples=[{"rows": [SAMPLE_DOCUMENT_ROW]}])
    letters: LetterShelf | None = Field(default=None, description="Present when place is letters. The rows carry the revision used to change a letter.", examples=[{"rows": []}])


class View(Described):
    ok: bool = Field(description="Always true in a 200 answer.", examples=[True])
    data: ViewData = Field(
        description="What Legion knows now. Other keys, such as guardians, runs, project and problems, are plain objects for the page's drawing. A key with no value can be absent.",
        examples=[SAMPLE_DATA],
    )
    display: ViewDisplay = Field(
        description="The same facts made ready for drawing. Other keys are plain objects for the page's drawing only, and their form can change. An empty value can be absent.",
        examples=[SAMPLE_DISPLAY],
    )
    warnings: list[str] = Field(default=[], description="Things to tell the owner about this reading. Absent when there are none.", examples=[["A run could not be read."]])
    token: TokenShown | None = Field(
        default=None, description="Which token asked. Absent when the dashboard page on the Legion computer asked with its own key.", examples=[{"name": "Tablet", "right": "read"}]
    )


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
    mode: Literal["simple", "topics"] = Field(description="In simple mode a letter names no topic and the only topic has the id null. In topics mode a letter can name one.", examples=["topics"])
    capabilities: ChannelCapabilities = Field(description="What may pass in each direction.", examples=[{"toLegion": ["text"], "fromLegion": ["text"], "modes": ["simple", "topics"]}])
    topics: list[Topic] = Field(description="The topics of the channel.", examples=[[{"id": "t7", "name": "releases"}]])
    menu: list[MenuCommand] | None = Field(default=None, description="Commands to show. Present only when the channel has a menu.", examples=[[{"name": "status", "text": "Show what is running"}]])


class EntryFile(Described):
    id: str = Field(description="Part of the file address.", examples=[SAMPLE_PART])
    name: str = Field(description="File name.", examples=["page.png"])
    type: str = Field(description="Media type.", examples=["image/png"])
    size: int = Field(description="Size in bytes.", examples=[48211])
    voice: bool = Field(default=False, description="Present and true for a recorded voice message.", examples=[True])


class Entry(Described):
    id: str = Field(description="ID of the entry. Use it to fetch it and to report the result.", examples=[SAMPLE_ENTRY])
    kind: Literal["message", "command", "reaction"] = Field(description="A message to deliver, a change of the owner to apply, or an emoji to put on a message.", examples=["message"])
    topic: str | None = Field(default=None, description="Topic it belongs to. Absent for the part outside the topics.", examples=["t7"])
    provider_topic: str | None = Field(default=None, description="Your own ID of that topic, when you reported one.", examples=["thread-12"])
    message: str | None = Field(default=None, description="Your ID of the message that a reply or emoji belongs to.", examples=[SAMPLE_SENT])
    emoji: str | None = Field(default=None, description="The emoji of a reaction.", examples=["👀"])
    command: str | None = Field(default=None, description="For a command: mode_update, topic_add, topic_update, topic_delete or menu_update.", examples=["topic_update"])
    name: str | None = Field(default=None, description="For a command: the new topic name.", examples=["releases"])
    mode: str | None = Field(default=None, description="For a command: the new mode.", examples=["topics"])
    items: list[MenuCommand] | None = Field(default=None, description="For menu_update: the commands to show now.", examples=[[{"name": "status", "text": "Show what is running"}]])
    text: str | None = Field(default=None, description="Text of a message. Only in the single-entry answer.", examples=["The new page is ready."])
    files: list[EntryFile] | None = Field(default=None, description="Files of a message. Only in the single-entry answer.", examples=[[SAMPLE_ENTRY_FILE]])
