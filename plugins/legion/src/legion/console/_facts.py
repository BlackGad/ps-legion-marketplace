from dataclasses import dataclass


@dataclass(frozen=True)
class Facts:
    values: dict[str, str]
