from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from legion.console._box_row import BoxRow
from legion.console._cell import Cell

if TYPE_CHECKING:
    from legion.console._view import View


@dataclass(frozen=True)
class ListFilter:
    id: str
    label: str
    count: int | None = None


@dataclass(frozen=True)
class Box:
    id: str
    title: Cell
    rows: list[BoxRow]
    badge: Cell = field(default_factory=Cell)
    detail: View | None = None
    target: str = ""
    separate: bool = False
    attention: bool = False
    intro: list[Cell] = field(default_factory=list)
    timeline: bool = False
    footer: BoxRow | None = None  # A last row of its own, below the timeline.
    context: str = ""
    read_failed: bool = False
    framed: bool = True
    filters: list[ListFilter] = field(default_factory=list)
    searchable: bool = False
    default_filter: str = "all"
    popup_accounts: list[BoxRow] = field(default_factory=list)

    @property
    def is_list(self) -> bool:
        return bool(self.filters) or self.searchable
