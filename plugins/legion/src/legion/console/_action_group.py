from collections.abc import Sequence
from dataclasses import dataclass, field

from legion.console._action import Action
from legion.console._cell import Cell
from legion.console._list_piece import ListPiece
from legion.console._view import View


@dataclass(frozen=True)
class ActionGroup[T]:
    actions: Sequence[Action[T]]
    heading: str | Cell = ""
    columns: list[str] = field(default_factory=list)
    empty: str = ""
    compact_columns: list[int] = field(default_factory=list)
    rule: bool = False
    separate_rows: bool = False
    right_state: bool = False
    listing: ListPiece | None = None
    content: View | None = None
