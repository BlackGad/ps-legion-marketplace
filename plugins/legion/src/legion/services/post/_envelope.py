from typing import Literal

from pydantic import BaseModel, ConfigDict

from legion.services.post._mailbox import Mailbox


type MailView = Literal["all", "waiting", "taken", "others"]


class Envelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    letter_id: str
    sequence: int
    source: Mailbox | None
    source_session: str
    destination: Mailbox
    message_id: str
    reply_to: str | None
    reply_session: str | None
    first_line: str
    saved_at: float
    authority: Literal["information", "owner_word"] = "information"
    source_name: str | None = None
    source_channel: str | None = None
    source_topic: str | None = None
    what_comes_in: str | None = None
    answer_missing: bool = False
    state: Literal["new", "taken", "done"]
    taken_guardian: str | None
    taken_session: str | None
    taken_conversation: str | None
    taken_at: float | None
    done_at: float | None
    note: str | None
