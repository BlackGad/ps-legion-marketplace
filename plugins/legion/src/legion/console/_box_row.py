from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from legion.console._cell import Cell

if TYPE_CHECKING:
    from legion.console._view import View


@dataclass(frozen=True)
class BoxRow:
    label: Cell
    value: Cell = field(default_factory=Cell)
    notes: list[Cell] = field(default_factory=list)
    id: str = ""
    detail: View | None = None
    context: str = ""
    compact_value: Cell | None = None
    fit_notes: bool = False
    mark: Cell = field(default_factory=Cell)
    wrap_value: bool = False  # Too long to stand beside the label, the value takes its own lines.
    target: str = ""  # Opens another entry in the page list.
    link: str = ""  # Opens with Enter from the details.
    compact_notes: list[Cell] | None = None
    compact_below: int = 40  # Under this width the compact value and notes are drawn.
    above: Literal["line", "nothing"] | None = None  # What parts it from the row before, in place of the box's own spacing.
    search_text: str = ""
    tags: tuple[str, ...] = ()
    group: str = ""
    group_date: str = ""
    day: str = ""
    note_value: Cell = field(default_factory=Cell)
    columns: tuple[Cell, Cell] | None = None
    list_tags: tuple[str, ...] = ()
    inline: bool = False
