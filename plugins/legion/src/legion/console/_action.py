from dataclasses import dataclass, field

from legion.console._cell import Cell


@dataclass(frozen=True)
class Action:
    key: str
    label: Cell
    cells: list[Cell] = field(default_factory=list)
