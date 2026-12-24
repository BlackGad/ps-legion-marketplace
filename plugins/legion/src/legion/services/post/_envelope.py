from typing import Literal

from pydantic import BaseModel, ConfigDict

from legion.services.post._mailbox import Mailbox


class Envelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    letter_id: str
    sequence: int
    source: Mailbox
    source_session: str
    destination: Mailbox
    message_id: str
    reply_to: str | None
    reply_session: str | None
    first_line: str
    saved_at: float
    authority: Literal["information"] = "information"
    state: Literal["new", "taken", "done"]
    taken_guardian: str | None
    taken_session: str | None
    taken_conversation: str | None
    taken_at: float | None
    done_at: float | None
    note: str | None
