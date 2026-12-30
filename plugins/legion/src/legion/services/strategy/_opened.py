# What a read of one item adds to it: its artifacts and those above it, and the path of its notes file.
# Full paths stand only in the answer, never in a saved file.

from collections.abc import Sequence
from pathlib import Path
from typing import cast

from legion.core._strategy_models import (
    ArtifactOwner,
    BacklogItem,
    BacklogList,
    ClosedItem,
    Goal,
    GoalShow,
    Milestone,
    ShownArtifact,
    Task,
)

# _packs imports the strategy package, so take the module here and look inside it when called.
from legion.services.artifacts import _packs
from legion.services.strategy._read import state_folder
from legion.services.strategy._write_models import Place

Opened = Goal | Milestone | Task | BacklogItem | ClosedItem


def _owner(item: Opened) -> ArtifactOwner:
    if isinstance(item, ClosedItem):
        return ArtifactOwner(kind=item.kind, id=item.id, title=item.title)
    if isinstance(item, Task):
        return ArtifactOwner(kind="task", id=f"{item.milestone_id}/{item.id}", title=item.title)
    kind = "goal" if isinstance(item, Goal) else "milestone" if isinstance(item, Milestone) else "backlog"
    return ArtifactOwner(kind=kind, id=item.id, title=item.title)


# The companion of an open item, the history file of a closed one.
def _notes(state: Path, item: Opened) -> str | None:
    if isinstance(item, ClosedItem):
        path = state / item.file if item.file else None
    else:
        goal, milestone = getattr(item, "goal_id", ""), getattr(item, "milestone_id", "")
        path = Place(state, _owner(item).kind, goal, milestone, item.id).companion
    return str(path) if path and path.is_file() else None


def _artifacts(repo: Path, chain: Sequence[Opened]) -> list[ShownArtifact] | None:
    packs = _packs.project_packs(repo)
    shown = []
    for item in chain:
        for identifier in item.artifact_ids:
            pack = packs.find(identifier)
            if pack is None:
                shown.append(ShownArtifact(id=identifier, on=_owner(item), missing=True))
                continue
            day = f"{identifier[:4]}-{identifier[4:6]}-{identifier[6:8]}"
            names = [file["name"] for file in cast(list[dict[str, str]], pack["files"])]
            details = {"title": pack["title"], "description": pack.get("description"), "day": day, "folder": str(packs.folder / identifier), "files": names}
            shown.append(ShownArtifact.model_validate({"id": identifier, "on": _owner(item), **details}))
    return shown or None


# `chain` is the item that was asked for, then what it stands in.
def _added(repo: Path, chain: Sequence[Opened]) -> dict[str, object]:
    return {"artifacts": _artifacts(repo, chain), "markdown": _notes(state_folder(repo), chain[0])}


def goal(repo: Path, report: GoalShow, reference: str) -> GoalShow:
    if report.goal is None:
        return report.model_copy(update=_added(repo, [report.closed])) if report.closed else report
    milestone_id, _, number = reference.partition("/")
    milestone = next((entry for entry in report.goal.milestones or [] if entry.id == milestone_id), None)
    task = next((entry for entry in milestone.tasks or [] if entry.id == number), None) if milestone else None
    return report.model_copy(update=_added(repo, [item for item in (task, milestone, report.goal) if item]))


def backlog(repo: Path, report: BacklogList) -> BacklogList:
    found = [*report.items, *report.closed]
    return report.model_copy(update=_added(repo, found[:1])) if found else report
