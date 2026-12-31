from dataclasses import dataclass, field

from legion.console._cell import Cell


@dataclass(frozen=True)
class PageEntry:
    id: str
    label: Cell
    badge: Cell = field(default_factory=Cell)
    context: str = ""
    compact_label: Cell | None = None
    parent: str = ""
