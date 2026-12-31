from dataclasses import dataclass

from legion.console._box_row import BoxRow
from legion.console._cell import Cell


@dataclass(frozen=True)
class ListPiece:
    headers: list[str]
    rows: list[list[Cell]]
    empty: str = ""
    separate_rows: bool = False
    right_state: bool = False
    opener: BoxRow | None = None
