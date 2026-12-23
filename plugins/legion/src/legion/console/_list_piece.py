from dataclasses import dataclass

from legion.console._cell import Cell


# With no headers, each row holds one line of text.
@dataclass(frozen=True)
class ListPiece:
    headers: list[str]
    rows: list[list[Cell]]
    empty: str = ""

    @classmethod
    def text(cls, lines: list[str], *, empty: str = "") -> "ListPiece":
        return cls([], [[Cell(line)] for line in lines], empty)
