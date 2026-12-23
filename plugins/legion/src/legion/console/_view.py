from dataclasses import dataclass

from legion.console._table import Table


@dataclass(frozen=True)
class View:
    pieces: list[Table]
    note: str = ""
