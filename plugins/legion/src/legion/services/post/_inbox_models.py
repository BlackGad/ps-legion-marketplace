from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest


class InboxRow(BaseModel):
    letter_id: str
    revision: int
    source: Mailbox | None
    source_name: str | None = None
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
    finished_bytes: int = 0


class InboxLetter(BaseModel):
    row: InboxRow
    manifest: Manifest
    replies: list[InboxRow]
    damaged_parts: list[str] = Field(default_factory=list)


class InboxSelection(BaseModel):
    letter_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    revision: int = Field(ge=0, lt=2**63)


class InboxRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    action: Literal["list", "all", "finished", "open", "give", "put_back", "delete", "delete_finished", "file"]
    selection: InboxSelection | None = None
    letter_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    guardian: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]*$")
    repository: Path | None = None
    days: Literal[1, 2, 3] = 3
    part_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    finished: list[InboxSelection] = Field(default_factory=list)


class InboxChanged(BaseModel):
    changed: bool
    current: InboxRow | None = None
