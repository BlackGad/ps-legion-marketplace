# The data a strategy write passes between its steps.

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from legion.core._strategy_models import NO_GOAL, NO_MILESTONE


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
    def companion(self) -> Path:
        if self.kind in ("goal", "milestone"):
            return self.folder / f"{self.kind}.md"
        return self.collection / f"{self.id}.md"

    @property
    def on_its_own(self) -> bool:
        return self.goal == NO_GOAL and (self.kind == "milestone" or self.milestone == NO_MILESTONE)

    # Work without a parent leaves for the history when it ends.
    @property
    def leaves(self) -> bool:
        return self.kind in ("goal", "backlog") or self.on_its_own

    # The place of what lies inside: only its folder and order count.
    @property
    def children(self) -> Optional["Place"]:
        if self.kind == "goal":
            return Place(self.state, "milestone", self.id)
        return Place(self.state, "task", self.goal, self.id) if self.kind == "milestone" else None

    @property
    def order(self) -> Path:
        return self.collection / "order.json"

    @property
    def owned(self) -> list[Path]:
        if self.kind in ("goal", "milestone"):
            return [self.folder]
        return [self.file, self.companion]


@dataclass(frozen=True)
class PlacedItem[Model]:
    place: Place
    item: Model


# One item with the bytes of its companion file, if it has one.
@dataclass(frozen=True)
class Content:
    place: Place
    item: Any
    words: Optional[bytes]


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
    finished: Place | None = None
    filed: Path | None = None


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
