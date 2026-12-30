# The artifacts of the item a read selected and of what it stands in.
# Full paths stand only in the answer, never in a saved file.

from collections.abc import Sequence
from pathlib import Path
from typing import cast

from legion.core._strategy_models import (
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


def with_artifacts[Report: (GoalShow, BacklogList)](repo: Path, report: Report, chain: Sequence[Goal | Milestone | Task | BacklogItem | ClosedItem]) -> Report:
    packs = _packs.project_packs(repo)
    shown = []
    for item in chain:
        kind = item.kind if isinstance(item, ClosedItem) else "backlog" if isinstance(item, BacklogItem) else type(item).__name__.lower()
        owner = {"kind": kind, "id": f"{item.milestone_id}/{item.id}" if isinstance(item, Task) else item.id, "title": item.title}
        for identifier in item.artifact_ids:
            details: dict[str, object] = {"missing": True}
            if pack := packs.find(identifier):
                day = f"{identifier[:4]}-{identifier[4:6]}-{identifier[6:8]}"
                details = {"title": pack["title"], "description": pack.get("description"), "day": day, "folder": str(packs.folder / identifier)}
                details["files"] = [file["name"] for file in cast(list[dict[str, str]], pack["files"])]
            shown.append(ShownArtifact.model_validate({"id": identifier, "on": owner, **details}))
    return report.model_copy(update={"artifacts": shown or None})
