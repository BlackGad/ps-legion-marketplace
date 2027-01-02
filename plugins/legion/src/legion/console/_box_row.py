from __future__ import annotations

from dataclasses import dataclass, field

from legion.console._cell import Cell


@dataclass(frozen=True)
class BoxRow:
    label: Cell
    value: Cell = field(default_factory=Cell)
    notes: list[Cell] = field(default_factory=list)
    id: str = ""
