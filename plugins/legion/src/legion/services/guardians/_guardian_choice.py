from dataclasses import dataclass
from typing import Literal

from legion.services.guardians._guardian import Guardian

GuardianSelection = Literal["explicit", "first"]


@dataclass(frozen=True)
class GuardianChoice:
    id: str
    selection: GuardianSelection
    identity: Guardian | None = None
    profile: str | None = None
