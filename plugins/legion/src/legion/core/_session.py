from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from unicodedata import category


def validate_title(title: str) -> None:
    if len(title) > 60:
        raise ValueError("A session title must be at most 60 characters.")
    if not title.strip() or title.splitlines() != [title] or any(category(char) in {"Cc", "Cf", "Cs"} and char not in "\u200c\u200d" for char in title):
        raise ValueError("A session title must be one non-empty line without control characters.")


@dataclass(frozen=True)
class Session:
    id: str
    guardian: str
    tool: str
    account: str
    folder: Path
    created: datetime
    last_used: datetime
    title: str | None = None
    title_by_owner: bool = False
