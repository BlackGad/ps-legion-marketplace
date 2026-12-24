# The data a strategy write passes between its steps.

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional


@dataclass(frozen=True)
class Place:
    state: Path
    kind: str
    goal: str = ""
    milestone: str = ""
    id: str = ""

    @property
    def collection(self) -> Path:
        goals = self.state / "goals"
        if self.kind == "goal":
            return goals
        if self.kind == "milestone":
            return goals / self.goal / "milestones"
        if self.kind == "task":
            return goals / self.goal / "milestones" / self.milestone / "tasks"
        return self.state / "backlog"

    @property
    def folder(self) -> Path:
        return self.collection / self.id

    @property
    def file(self) -> Path:
        if self.kind in ("goal", "milestone"):
            return self.folder / f"{self.kind}.json"
        return self.collection / f"{self.id}.json"

    @property
    def companion(self) -> Optional[Path]:
        if self.kind in ("goal", "milestone"):
            return self.folder / f"{self.kind}.md"
        return self.collection / f"{self.id}.md" if self.kind == "backlog" else None

    @property
    def order(self) -> Path:
        return self.collection / "order.json"

    @property
    def owned(self) -> list[Path]:
        if self.kind in ("goal", "milestone"):
            return [self.folder]
        return [self.file, *([self.companion] if self.companion else [])]


@dataclass(frozen=True)
class PlacedItem[Model]:
    place: Place
    item: Model


@dataclass(frozen=True)
class Move:
    source: Path
    destination: Path


@dataclass
class Change:
    writes: dict[Path, bytes] = field(default_factory=dict)
    companions: dict[Path, bytes] = field(default_factory=dict)
    created: set[Path] = field(default_factory=set)  # Files in `writes` that the plan found absent.
    removes: list[Path] = field(default_factory=list)
    move: Optional[Move] = None

    @property
    def paths(self) -> list[Path]:
        return [*self.writes, *self.companions, *self.removes, *([self.move.source, self.move.destination] if self.move else [])]

    @property
    def trees(self) -> list[Path]:
        # What leaves its place: removed files and folders, and a moved folder.
        return [*self.removes, *([self.move.source] if self.move else [])]


@dataclass
class Outcome:
    result: dict[str, object]
    subject: str = ""
    why: str = ""
    change: Change = field(default_factory=Change)


@dataclass
class Files:
    # State-relative paths a change touches.
    created: set[Path]
    rewritten: set[Path]
    removed: set[Path]


@dataclass
class Snapshot:
    files: Files
    hashes: dict[Path, Optional[str]]  # Absolute path to a BLAKE2b digest, or None for absent.
