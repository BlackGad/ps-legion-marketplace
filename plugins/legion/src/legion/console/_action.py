from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from legion.console._cell import Cell
from legion.console._shortcut import Shortcut


@dataclass(frozen=True)
class Action[T]:
    id: str
    label: Cell
    run: Callable[[], T]
    cells: list[Cell] = field(default_factory=list)
    enter: str = "Select"
    shortcuts: Sequence[Shortcut[T]] = ()
