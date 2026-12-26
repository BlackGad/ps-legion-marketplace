import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from unicodedata import category

from legion.services.sessions._conversation import Conversation

RECENT = timedelta(hours=1)
CALL_ID_PATTERN = re.compile(r"[0-9a-f]{4}-[0-9a-f]{32}", re.IGNORECASE)


def validate_title(title: str) -> None:
    if len(title) > 60:
        raise ValueError("A session title must be at most 60 characters.")
    if not title.strip() or title.splitlines() != [title] or any(category(char) in {"Cc", "Cf", "Cs"} and char not in "\u200c\u200d" for char in title):
        raise ValueError("A session title must be one non-empty line without control characters.")
    if CALL_ID_PATTERN.search(title):
        raise ValueError("Keep call IDs out of session titles.")


def activity_text(at: datetime, now: datetime | None = None, *, clock: bool = False) -> str:
    now = now or datetime.now(UTC)
    if clock:
        local = at.astimezone()
        today = now.astimezone().date()
        days = (today - local.date()).days
        if days == 0:
            return f"today {local:%H:%M}"
        if days == 1:
            return f"yesterday {local:%H:%M}"
        return f"{local.day} {local:%b %Y %H:%M}"
    minutes = (now - at) // timedelta(minutes=1)
    if minutes < 1:
        return "active just now"
    if minutes < 60:
        return f"active {minutes} min ago"
    hours = minutes // 60
    if hours < 24:
        return f"active {hours} {'hour' if hours == 1 else 'hours'} ago"
    days = hours // 24
    return "active yesterday" if days == 1 else f"active {days} days ago"


@dataclass(frozen=True)
class Session:
    id: str
    guardian: str
    created: datetime
    title: str | None = None
    title_by_owner: bool = False
    pinned: bool = False
    conversations: list[Conversation] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # Its conversation records that cannot be read.

    @property
    def latest(self) -> Conversation | None:
        return self.conversations[0] if self.conversations else None

    @property
    def last_activity(self) -> datetime:
        return self.latest.last_activity if self.latest else self.created
