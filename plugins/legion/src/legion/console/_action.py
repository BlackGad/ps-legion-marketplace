from dataclasses import dataclass

from legion.console._cell import Cell


@dataclass(frozen=True)
class Action:
    key: str
    label: Cell
