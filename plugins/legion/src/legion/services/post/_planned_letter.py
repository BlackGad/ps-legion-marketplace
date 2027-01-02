from pydantic import AwareDatetime, Field

from legion.services.post._envelope import LetterId
from legion.services.post._mailbox import GuardianName, Mailbox
from legion.services.post._manifest import Manifest


class PlannedLetter(Manifest):
    letter_id: LetterId
    at: AwareDatetime
    writer: GuardianName
    session: str
    conversation: str
    destination: Mailbox
    waiting_reason: str | None = Field(default=None, exclude_if=lambda reason: reason is None)
