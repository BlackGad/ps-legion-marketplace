from collections.abc import Sequence
from dataclasses import dataclass

from legion.console._cell import Cell


@dataclass(frozen=True)
class Lines:
    lines: Sequence[str | Cell]
    empty: str = ""
    compact: bool = False
