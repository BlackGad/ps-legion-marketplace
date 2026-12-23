from dataclasses import dataclass


@dataclass(frozen=True)
class Problem:
    message: str
    fix: str
