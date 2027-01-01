from hashlib import blake2s
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest

LETTER_ID = r"[0-9a-f]{32}"
LetterId = Annotated[str, Field(pattern=rf"^{LETTER_ID}$")]


type MailView = Literal["all", "waiting", "taken", "others"]


def inbox_revision(state: str, taken_at: float | None, receiver: str) -> str:
    return blake2s(f"{state}:{taken_at}:{receiver}".encode(), digest_size=8).hexdigest()


class LetterSummary(BaseModel):
    letter_id: str
    source: Mailbox | None
    destination: Mailbox
    first_line: str
    saved_at: float
    source_name: str | None = None
    source_kind: str | None = Field(default=None, exclude_if=lambda value: value is None)
    topic_name: str | None = None
    state: Literal["new", "taken", "done"]
    taken_guardian: str | None
    taken_at: float | None
    done_at: float | None
    note: str | None


class Envelope(LetterSummary):
    model_config = ConfigDict(frozen=True)

    sequence: int
    waiting_since: float | None = Field(default=None, exclude=True)
    size: int = Field(default=0, exclude=True)
    source_session: str
    message_id: str
    reply_to: str | None
    reply_session: str | None
    authority: Literal["information", "owner_word", "order"] = "information"
    source_channel: str | None = None
    source_topic: str | None = None
    what_comes_in: str | None = None
    answer_missing: bool = False
    edits: str | None = Field(default=None, exclude_if=lambda value: value is None)
    taken_session: str | None
    taken_conversation: str | None

    @property
    def from_dashboard(self) -> bool:
        return self.source is None and self.source_channel is None

    @property
    def dashboard_order(self) -> bool:
        # Another Guardian that gets the letter has only information.
        return self.from_dashboard and self.authority == "order"

    @property
    def revision(self) -> str:
        return inbox_revision(self.state, self.taken_at, self.destination.key)


class EmojiNotice(BaseModel):
    emoji: str
    message: str


class Letter(BaseModel):
    model_config = ConfigDict(frozen=True)

    envelope: Envelope
    manifest: Manifest
    previous_text: str | None = Field(default=None, exclude_if=lambda value: value is None)
    owner_emojis: list[EmojiNotice] = Field(default_factory=list, exclude_if=lambda value: not value)
