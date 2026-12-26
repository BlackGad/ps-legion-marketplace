from collections.abc import Sequence
from dataclasses import dataclass

from legion.console._cell import Cell


@dataclass(frozen=True)
class ListPiece:
    headers: list[str]
    rows: list[list[Cell]]
    empty: str = ""
    separate_rows: bool = False
    right_state: bool = False
    peers: Sequence[list[Cell]] = ()  # Rows of other lists on the same page whose columns line up with these.
