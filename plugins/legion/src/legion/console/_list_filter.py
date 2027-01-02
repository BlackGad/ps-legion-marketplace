from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ListFilter:
    id: str
    label: str
    count: int | None = None
