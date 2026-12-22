from typing import Literal

from pydantic import BaseModel, ConfigDict

from legion.services.post._mailbox import Mailbox


class Envelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    letter_id: str
    sequence: int
    source: Mailbox
    destination: Mailbox
    message_id: str
    reply_to: str | None
    saved_at: float
    authority: Literal["information"] = "information"
    delivered_at: float | None
    delivered_by: str | None
    handled_at: float | None
    handled_by: str | None
