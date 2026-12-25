from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from legion.core._settings_models import MAX_FINISHED_LETTER_DAYS
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest

REVISION_PATTERN = r"^[0-9a-f]{16}$"
INBOX_LIMIT = 100
ATTENTION_SECONDS = 86400


@dataclass
class InboxAttention:
    count: int
    ids: list[str]


class InboxRow(BaseModel):
    letter_id: str
    revision: str
    source: Mailbox | None
    source_name: str | None = None
    topic_name: str | None = None
    destination: Mailbox
    state: Literal["new", "taken", "done"]
    first_line: str
    saved_at: float
    taken_guardian: str | None
    taken_at: float | None
    done_at: float | None
    note: str | None
    reason: str = ""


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
    letter_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    revision: str = Field(pattern=REVISION_PATTERN)


class InboxRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    action: Literal["count", "list", "all", "finished", "open", "give", "put_back", "delete", "delete_finished", "delete_outgoing", "expiring", "file"]
    selection: InboxSelection | None = None
    letter_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    guardian: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]*$")
    repository: Path | None = None
    # None lists the whole time that finished letters are kept.
    days: int | None = Field(default=None, ge=1, le=MAX_FINISHED_LETTER_DAYS)
    part_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    # Bulk deletion takes only entries that the page counted.
    oldest: float | None = Field(default=None, allow_inf_nan=False)
    read_at: float | None = Field(default=None, allow_inf_nan=False)


class ExpiringLetters(BaseModel):
    count: int
    size: int


class InboxChanged(BaseModel):
    changed: bool
    current: InboxRow | None = None
    reason: str | None = None
