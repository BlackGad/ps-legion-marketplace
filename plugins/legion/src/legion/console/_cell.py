from dataclasses import dataclass
from typing import Literal

CellRole = Literal["account", "low", "empty", "side", "add", "danger", "hint_key", "hint", "title"]


@dataclass(frozen=True)
class Cell:
    text: str
    short: str | None = None
    role: CellRole | None = None
    group_message: bool = False
