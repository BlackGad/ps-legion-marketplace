from collections.abc import Mapping
from dataclasses import dataclass

from legion.console._cell import Cell


@dataclass(frozen=True)
class Facts:
    values: Mapping[str, str | Cell]
    indent: str = ""
