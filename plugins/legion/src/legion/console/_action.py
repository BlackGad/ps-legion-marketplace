from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from legion.console._cell import Cell


@dataclass(frozen=True)
class Action[T]:
    id: str
    label: Cell
    run: Callable[[], T] | None
    cells: list[Cell] = field(default_factory=list)
    enter: str = "Select"
    shortcuts: Sequence[Action[T]] = ()
    key: str | None = None
    detail_rows: Sequence[list[Cell]] = ()
    # A line below the row, shown only while the row is the current choice.
    help: str = ""
    stay: bool = False
    # Read-driven focus can skip a row that is still reachable with the arrows.
    default_focus: bool = True
