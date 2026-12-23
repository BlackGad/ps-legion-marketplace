from dataclasses import dataclass


@dataclass(frozen=True)
class Section:
    title: str
