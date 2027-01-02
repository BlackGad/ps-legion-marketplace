from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from legion.core._settings_models import MAX_FINISHED_LETTER_DAYS
from legion.services.post._envelope import LetterId, LetterSummary
from legion.services.post._mailbox import GuardianName
from legion.services.post._manifest import Manifest
from legion.services.post._part import PartId

REVISION_PATTERN = r"^[0-9a-f]{16}$"
INBOX_LIMIT = 100
ATTENTION_SECONDS = 86400


@dataclass
class InboxAttention:
    count: int
    ids: list[str]


type AttentionKind = Literal["choose", "deleted", "waiting", "taken"]


class InboxReason(BaseModel):
    kind: AttentionKind
    detail: str = ""

    def text(self, name: str = "") -> str:
        match self.kind:
            case "choose":
                return "Choose a Guardian"
            case "deleted":
                return f"{name or self.detail} is deleted"
            case "waiting":
                return f"Waiting since {self.detail}" if self.detail == "yesterday" else f"Waiting {self.detail.removesuffix(' ago')}"
            case "taken":
                return f"Taken by {name}, {self.detail}"


class InboxRow(LetterSummary):
    revision: str
    reason: str = ""
    attention: InboxReason | None = Field(default=None, exclude_if=lambda value: value is None)


class InboxListing(BaseModel):
    letters: list[InboxRow]
    other_count: int = 0
    total: int = 0
    finished_bytes: int = 0
    read_at: float | None = None
    outgoing_count: int = 0
    # None while the owner's number cannot be read.
    keep_days: int | None = None


class InboxLetter(BaseModel):
    row: InboxRow
    manifest: Manifest
    replies: list[InboxRow]
    what_comes_in: str | None = None


class InboxSelection(BaseModel):
    letter_id: LetterId
    revision: str = Field(pattern=REVISION_PATTERN)


class InboxRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    action: Literal["count", "list", "all", "finished", "open", "give", "put_back", "delete", "delete_finished", "delete_outgoing", "expiring", "file"]
    selection: InboxSelection | None = None
    letter_id: LetterId | None = None
    guardian: GuardianName | None = None
    repository: Path | None = None
    # None lists the whole time that finished letters are kept.
    days: int | None = Field(default=None, ge=1, le=MAX_FINISHED_LETTER_DAYS)
    part_id: PartId | None = None
    # Bulk deletion takes only entries that the page counted.
    oldest: float | None = Field(default=None, allow_inf_nan=False)
    read_at: float | None = Field(default=None, allow_inf_nan=False)


class ExpiringLetters(BaseModel):
    count: int
    size: int


class InboxChanged(BaseModel):
    changed: bool
    # The dashboard sends this in its revision header.
    revision: str | None = Field(default=None, exclude=True)
    current: InboxRow | None = None
    reason: str | None = None
