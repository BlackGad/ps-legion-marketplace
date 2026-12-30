from dataclasses import dataclass

from legion.console._box import Box


@dataclass(frozen=True)
class BoxGrid:
    columns: list[list[Box]]
    minimum_width: int = 100
    left_percent: int = 50
    box_width: int = 0
