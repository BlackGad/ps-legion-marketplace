# Where the goals, milestones, tasks and backlog items of one state folder live, and reading them there for a write.
# A damaged or missing record refuses the write; _read.py reports it as a finding instead.

import json
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from pydantic import TypeAdapter, ValidationError

from legion.core._strategy_models import BacklogItem, Goal, Milestone, Task, TaskNumber, TimestampId
from legion.services.strategy._read import StrategyError, task_key
from legion.services.strategy._write_inputs import Target
from legion.services.strategy._write_models import Place

STALE = "changed since you read it; read it again"


MODELS: dict[str, type[Any]] = {"goal": Goal, "milestone": Milestone, "task": Task, "backlog": BacklogItem}


def invalid_text(error: ValidationError) -> str:
    problems = []
    for found in error.errors(include_url=False, include_input=False):
        place = ".".join(str(part) for part in found["loc"])
        message = found["msg"].removeprefix("Value error, ")
        problems.append(f"{place}: {message}" if place else message)
    return "\n".join(problems)


def check_id(adapter_type: Any, value: Optional[str], name: str) -> str:
    try:
        return TypeAdapter(adapter_type).validate_python(value)
    except ValidationError:
        raise StrategyError(f"{name}: not a valid id") from None


def place_of(state: Path, kind: str, ident: Optional[str], goal: Optional[str] = None, milestone: Optional[str] = None) -> Place:
    if kind == "task":
        number = check_id(TaskNumber, ident, "id")
        return Place(state, kind, check_id(TimestampId, goal, "goalId"), check_id(TimestampId, milestone, "milestoneId"), number)
    identifier = check_id(TimestampId, ident, "id")
    if kind == "milestone":
        return Place(state, kind, check_id(TimestampId, goal, "goalId"), id=identifier)
    return Place(state, kind, id=identifier)


def refuse_links(state: Path, path: Path) -> None:
    current = path
    while current != state.parent:
        if current.is_symlink():
            raise StrategyError("links are not followed")
        current = current.parent


def stored(place: Place, missing: str | StrategyError = STALE) -> Any:
    refuse_links(place.state, place.file)
    if not place.file.is_file():
        raise StrategyError(missing) if isinstance(missing, str) else missing
    try:
        return MODELS[place.kind].model_validate_json(place.file.read_text(encoding="utf-8"))
    except ValidationError as error:
        raise StrategyError(f"{place.file.name}: {invalid_text(error)}") from None
    except (OSError, ValueError) as error:
        raise StrategyError(f"{place.file.name}: {error}") from None


def read_order(path: Path) -> list[str]:
    if not path.is_file():
        return []
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = None
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value) or len(set(value)) < len(value):
        raise StrategyError(f"{path.name}: the order must be a list of unique ids")
    return value


def open_ids(place: Place) -> list[str]:
    folder = place.collection
    if not folder.is_dir():
        return []
    if place.kind in ("goal", "milestone"):
        return sorted(child.name for child in folder.iterdir() if (child / f"{place.kind}.json").is_file())
    return sorted(path.stem for path in folder.glob("*.json") if path.name != "order.json")


def new_id(collection: Path, suffix: str) -> str:
    while True:
        identifier = datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        if not (collection / identifier).exists() and not (collection / f"{identifier}{suffix}").exists():
            return identifier


def history_link(state: Path, name: Optional[str]) -> str:
    folder = state / "history"
    path = Path(os.path.normpath(folder / (name or "")))
    if not name or not path.is_relative_to(folder) or path.is_symlink() or folder.is_symlink() or not path.is_file():
        raise StrategyError("historyFile must name an existing history file")
    return path.relative_to(folder).as_posix()


def check_parents(state: Path, kind: str, goal: Optional[str], milestone: Optional[str]) -> None:
    if kind in ("milestone", "task"):
        stored(place_of(state, "goal", goal), missing=f"item {goal} not found")
    if kind == "task":
        found = stored(place_of(state, "milestone", milestone, goal), missing=f"item {milestone} not found")
        if found.goal_id != goal:
            raise StrategyError("milestoneId: the milestone belongs to another goal")


def text_value(value: object) -> Optional[str]:
    return value if isinstance(value, str) else None


def tasks_of(milestone: Place) -> Iterator[tuple[Place, Task]]:
    tasks = Place(milestone.state, "task", milestone.goal, milestone.id)
    refuse_links(milestone.state, tasks.collection)
    for number in sorted(open_ids(tasks), key=task_key):
        place = place_of(milestone.state, "task", number, milestone.goal, milestone.id)
        task = stored(place)
        yield place, task


def _source_candidates(state: Path, kind: str, ident: str) -> Iterator[Place]:
    goals = Place(state, "goal")
    refuse_links(state, goals.collection)
    for goal in open_ids(goals):
        if kind == "milestone":
            yield Place(state, kind, goal, id=ident)
            continue
        milestones = Place(state, "milestone", goal)
        refuse_links(state, milestones.collection)
        for milestone in open_ids(milestones):
            yield Place(state, kind, goal, milestone, ident)


def source_place(state: Path, kind: str | None, raw: dict[str, object], target: Target, action: str) -> Place:
    ident = text_value(raw.get("id"))
    goal = text_value(raw.get("goalId"))
    milestone = text_value(raw.get("milestoneId"))
    target_goal = None if action == "move" else target.goal_id
    problems = []
    if target_goal is not None and (goal or (ident if kind == "goal" else None)) not in (None, target_goal):
        problems.append("item not found under target.goalId; it contradicts the item's goal")
    if target.milestone_id is not None and milestone not in (None, target.milestone_id):
        problems.append("item not found under target.milestoneId; it contradicts item.milestoneId")
    if target.milestone_id is not None and (kind == "goal" or (kind == "milestone" and target.milestone_id != ident)):
        problems.append("item not found under target.milestoneId; check the milestone ID")
    if problems:
        raise StrategyError("\n".join(problems))
    goal = goal or target_goal
    milestone = milestone or (None if kind == "milestone" else target.milestone_id)
    if kind in ("goal", "backlog") or (kind == "milestone" and goal) or (kind == "task" and goal and milestone):
        return place_of(state, kind, ident, goal, milestone)
    identifier = check_id(TaskNumber if kind == "task" else TimestampId, ident, "id")
    candidates = iter([Place(state, "goal", id=identifier), *_source_candidates(state, "milestone", identifier)]) if kind is None else _source_candidates(state, kind, identifier)
    match = None
    for candidate in candidates:
        candidate_goal = candidate.id if candidate.kind == "goal" else candidate.goal
        if (goal and candidate_goal != goal) or (milestone and candidate.milestone != milestone):
            continue
        refuse_links(state, candidate.file)
        if candidate.file.is_file():
            if match is not None:
                raise StrategyError(f"item {identifier} is ambiguous; send item.goalId and item.milestoneId or target.kind as needed")
            match = candidate
    if match is None:
        raise StrategyError(f"item {identifier} not found")
    return place_of(state, match.kind, identifier, match.goal, match.milestone)
