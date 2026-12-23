from collections.abc import Callable
from dataclasses import dataclass

from legion.console._cell import Cell


@dataclass(frozen=True)
class Shortcut[T]:
    key: str
    label: Cell
    run: Callable[[], T]
