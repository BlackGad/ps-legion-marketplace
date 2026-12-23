from dataclasses import dataclass


@dataclass(frozen=True)
class Lines:
    lines: list[str]
    empty: str = ""
