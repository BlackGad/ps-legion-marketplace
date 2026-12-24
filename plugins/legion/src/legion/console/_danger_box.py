from collections.abc import Mapping
from dataclasses import dataclass

from legion.console._cell import Cell


@dataclass(frozen=True)
class DangerBox:
    title: str
    facts: Mapping[str, str | Cell]
    last_line: str
    confirmation: str
    more_label: str = ""
    more_facts: Mapping[str, str | Cell] | None = None
