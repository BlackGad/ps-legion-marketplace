from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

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
