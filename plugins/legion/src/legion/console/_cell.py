from dataclasses import dataclass, field
from typing import Literal

CellRole = Literal[
    "tool", "guardian", "channel", "id", "recent", "review", "muted", "low", "empty", "side", "add", "danger", "hint_key", "hint", "title", "owner", "running", "done", "line", "column", "section"
]
Mark = Literal["account", "pool_member", "current", "running", "review", "done", "waiting", "low", "missing", "add", "bullet", "more", "filled", "unfilled"]


@dataclass(frozen=True)
class Cell:
    text: str = ""
    role: CellRole | None = None
    group_message: bool = False
    parts: list["Cell"] = field(default_factory=list)
    below: list["Cell"] = field(default_factory=list)
    mark: Mark | None = None
    repeat: int = 1
    tool_color: str | None = None
    tool_color_16: str | None = None
    fallback: str | None = None
    hide_when_tight: bool = False
    hide_without_bar: bool = False
    word_limit: bool = False
    wide: bool = False  # In a list it may run over the empty columns after it and does not widen its own.
