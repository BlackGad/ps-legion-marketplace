from dataclasses import dataclass
from typing import Literal

from legion.core._guardian import Guardian

GuardianSelection = Literal["assigned", "explicit", "first"]


@dataclass(frozen=True)
class GuardianChoice:
    id: str
    selection: GuardianSelection
    identity: Guardian | None = None
    profile: str | None = None
