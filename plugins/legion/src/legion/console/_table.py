from dataclasses import dataclass

from legion.console._cell import Cell


@dataclass(frozen=True)
class Table:
    headers: list[str]
    blocks: list[list[list[Cell]]]
