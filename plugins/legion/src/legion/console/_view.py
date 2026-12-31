from collections.abc import Sequence
from dataclasses import dataclass

from legion.console._box_grid import BoxGrid
from legion.console._cell import Cell
from legion.console._danger_box import DangerBox
from legion.console._facts import Facts
from legion.console._lines import Lines
from legion.console._list_piece import ListPiece
from legion.console._problem import Problem
from legion.console._section import Section
from legion.console._table import Table


@dataclass(frozen=True)
class Gutter:
    view: "View"
    first: Cell
    rest: Cell


@dataclass(frozen=True)
class Markdown:
    text: str


Piece = Section | Table | ListPiece | Lines | Facts | Problem | DangerBox | BoxGrid | Gutter | Markdown


@dataclass(frozen=True)
class View:
    pieces: Sequence[Piece]
    note: str | Cell = ""
    header: bool = False
    read_failed: bool = False
    failed_openers: frozenset[str] = frozenset()
    frame_title: str = ""
    frame_tail: int = 0
    repeat_cut_title: bool = False
    inline_detail: tuple[Cell, "View"] | None = None
