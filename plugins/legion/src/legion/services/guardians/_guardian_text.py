from dataclasses import dataclass
from typing import Literal

type GuardianTextField = Literal["profile.md", "notes.md"]


@dataclass(frozen=True)
class GuardianText:
    text: str
    tag: str | None
