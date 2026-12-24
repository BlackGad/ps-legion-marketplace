from dataclasses import dataclass

from legion.console._cell import Cell


@dataclass(frozen=True)
class Section:
    title: str | Cell
