# Where the goals, milestones, tasks and backlog items of one state folder live, and reading them there for a write.
# A damaged or missing record refuses the write; _read.py reports it as a finding instead.

import json
import os
import uuid
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from pydantic import TypeAdapter, ValidationError

from legion.core._home import is_reparse, tree_has_reparse
from legion.core._strategy_models import (
    NO_GOAL,
    NO_MILESTONE,
    BacklogItem,
    Goal,
    Milestone,
    Task,
    TaskNumber,
    TimestampId,
)
from legion.services.strategy._read import StrategyError, is_order, task_key
from legion.services.strategy._write_inputs import Target
from legion.services.strategy._write_models import Content, Place, PlacedItem

STALE = "changed since you read it; read it again"
MODELS: dict[str, type[Any]] = {"goal": Goal, "milestone": Milestone, "task": Task, "backlog": BacklogItem}


def invalid_text(error: ValidationError) -> str:
    problems = []
    for found in error.errors(include_url=False, include_input=False):
        place = ".".join(str(part) for part in found["loc"])
        message = found["msg"].removeprefix("Value error, ")
        problems.append(f"{place}: {message}" if place else message)
    return "\n".join(problems)


def text_value(value: object) -> Optional[str]:
    return value if isinstance(value, str) else None


def check_id(adapter_type: Any, value: Optional[str], name: str) -> str:
    try:
        return TypeAdapter(adapter_type).validate_python(value)
    except ValidationError:
        raise StrategyError(f"{name}: not a valid id") from None


def new_id(collection: Path, suffix: str) -> str:
    while True:
        identifier = datetime.now(UTC).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        if not (collection / identifier).exists() and not (collection / f"{identifier}{suffix}").exists():
            return identifier


def files_under(state: Path, folder: Path) -> list[Path]:
    def unreadable(error: OSError) -> None:
        raise StrategyError(f"could not read {Path(error.filename or folder).relative_to(state).as_posix()}")

    return [Path(root) / name for root, _, names in os.walk(folder, followlinks=False, onerror=unreadable) for name in names]


class Places:
    def __init__(self, state: Path, restore_commit: Callable[[Path], str] | None = None) -> None:
        self.state = state
        self.restore_commit = restore_commit or (lambda _path: "")

    def place(self, kind: str, ident: Optional[str], goal: Optional[str] = None, milestone: Optional[str] = None) -> Place:
        if kind == "task":
            number = check_id(TaskNumber, ident, "id")
            return Place(self.state, kind, check_id(TimestampId, goal, "goalId"), check_id(TimestampId, milestone, "milestoneId"), number)
        identifier = check_id(TimestampId, ident, "id")
        if kind == "milestone":
            return Place(self.state, kind, check_id(TimestampId, goal, "goalId"), id=identifier)
        return Place(self.state, kind, id=identifier)

    # The place of the items of one kind under these parents. The id is a stand-in: only the folder and order count.
    def siblings(self, kind: str, goal: Optional[str], milestone: Optional[str]) -> Place:
        return self.place(kind, "1" if kind == "task" else "20260101-000000-0000", goal, milestone)

    def refuse_links(self, path: Path) -> None:
        current = path
        while current != self.state.parent:
            if is_reparse(current):
                raise StrategyError("links are not followed")
            current = current.parent

    def stored(self, place: Place, missing: str | StrategyError = STALE) -> Any:
        self.refuse_links(place.file)
        if not place.file.is_file():
            raise StrategyError(missing) if isinstance(missing, str) else missing
        try:
            return MODELS[place.kind].model_validate_json(place.file.read_text(encoding="utf-8"), context="stored")
        except ValidationError as error:
            raise StrategyError(f"{place.file.name}: {invalid_text(error)}") from None
        except (OSError, ValueError) as error:
            raise StrategyError(f"{place.file.name}: {error}") from None

    def order(self, place: Place) -> list[str]:
        path = place.order
        if not path.is_file():
            return []
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            value = None
        if not is_order(value):
            raise StrategyError(f"{path.name}: the order must be a list of unique ids")
        return value

    def open_ids(self, place: Place) -> list[str]:
        folder = place.collection
        if not folder.is_dir():
            return []
        if place.kind in ("goal", "milestone"):
            return sorted(child.name for child in folder.iterdir() if (child / f"{place.kind}.json").is_file())
        return sorted(path.stem for path in folder.glob("*.json") if path.name != "order.json")

    def tasks(self, milestone: Place) -> Iterator[PlacedItem[Task]]:
        tasks = Place(self.state, "task", milestone.goal, milestone.id)
        self.refuse_links(tasks.collection)
        for number in sorted(self.open_ids(tasks), key=task_key):
            place = self.place("task", number, milestone.goal, milestone.id)
            yield PlacedItem(place, self.stored(place))

    # The item with everything inside it, parents first, in stored order and then by ID; and the files in its folder
    # that this walk did not read.
    def contents(self, place: Place, item: Any) -> tuple[list[Content], set[Path], list[Path]]:
        if place.children is None:
            return list(self._walk(place, item)), set(), []

        # Unreadable folders are named first: the link check can only refuse them.
        files = set(files_under(self.state, place.folder))
        if place.folder.is_symlink() or tree_has_reparse(place.folder):
            raise StrategyError("links are not followed")
        found = list(self._walk(place, item))
        known = {path for entry in found for path in (entry.place.file, entry.place.companion)}
        known.update(inside.order for entry in found if (inside := entry.place.children))
        return found, files, sorted(files - known)

    def _walk(self, place: Place, item: Any) -> Iterator[Content]:
        yield Content(place, item, self.companion(place))
        inside = place.children
        if inside is None:
            return
        folder = inside.collection
        self.refuse_links(folder)
        if folder.exists() and not folder.is_dir():
            raise StrategyError(f"{place.kind} {place.id}: {folder.name} is not a folder")
        folders = [child.name for child in folder.iterdir() if child.is_dir()] if inside.kind != "task" and folder.is_dir() else []
        names = self.open_ids(inside) if inside.kind == "task" else folders
        order = self.order(inside)
        children = [self.place(inside.kind, name, inside.goal, inside.milestone) for name in names]
        key = task_key if inside.kind == "task" else str
        for child in sorted(children, key=lambda child: (order.index(child.id) if child.id in order else len(order), key(child.id))):
            name = child.id
            found = self.stored(child, missing=f"milestone {name} has no milestone.json" if child.kind == "milestone" else STALE)
            if found.id != name or found.goal_id != child.goal or (child.kind == "task" and found.milestone_id != child.milestone):
                raise StrategyError(f"{child.kind} {name} does not belong in {place.kind} {place.id}")
            yield from self._walk(child, found)

    # The one reader of a companion: its bytes as they are, refused when they are not UTF-8 text.
    def companion(self, place: Place) -> Optional[bytes]:
        path = place.companion
        self.refuse_links(path)
        if not os.path.lexists(path):
            return None
        name = path.relative_to(self.state).as_posix()
        try:
            data = path.read_bytes()
            data.decode("utf-8")
        except OSError as error:
            raise StrategyError(f"could not read {name}: {error.strerror}") from None
        except UnicodeDecodeError:
            raise StrategyError(f"{name} is not UTF-8 text; save it as UTF-8, commit, then retry") from None
        return data

    def fixed_parent(self, place: Place) -> Goal | Milestone | None:
        self.refuse_links(place.file)
        name = place.file.relative_to(self.state).as_posix()
        if not place.file.is_file():
            folder = place.folder.is_dir()
            commit = self.restore_commit(place.file if folder else place.folder)
            if commit:
                scope = name if folder else f"{place.folder.relative_to(self.state).as_posix()} (including {name})"
                raise StrategyError(f"restore {scope} from state commit {commit}")
            if not place.folder.exists() or (folder and not tree_has_reparse(place.folder) and not files_under(self.state, place.folder)):
                return None
        else:
            try:
                found = self.stored(place)
            except StrategyError:
                found = None
            if found and found.id == place.id and found.status == "planned":
                if place.kind == "goal":
                    return found
                if found.goal_id == NO_GOAL and found.last_number is not None:
                    order = Place(self.state, "task", NO_GOAL, NO_MILESTONE).order
                    self.refuse_links(order)
                    if not found.last_number or order.is_file():
                        return found
                    name = order.relative_to(self.state).as_posix()
        raise StrategyError(f"restore {name} from the state's Git history")

    def check_parents(
        self,
        kind: str,
        goal: Optional[str],
        milestone: Optional[str],
        *,
        require_open: bool = False,
        fixed: Callable[[Place], Goal | Milestone] | None = None,
    ) -> Goal | Milestone | None:
        def parent(place: Place) -> Any:
            if fixed and place.id in (NO_GOAL, NO_MILESTONE):
                return fixed(place)
            return self.stored(place, missing=f"item {place.id} not found")

        found = None
        if kind in ("milestone", "task"):
            found = parent(self.place("goal", goal))
            if require_open and found.status in ("done", "dropped"):
                raise StrategyError(f"goal {found.title} is finished; choose an open one")
        if kind == "task":
            found = parent(self.place("milestone", milestone, goal))
            if found.goal_id != goal:
                raise StrategyError("milestoneId: the milestone belongs to another goal")
            if require_open and found.status in ("done", "dropped"):
                raise StrategyError(f"milestone {found.title} is finished; choose an open one")
        return found

    # The existing item a request names: its parents come from the item, the target or a search for the one match.
    def find(self, kind: str | None, raw: dict[str, object], target: Target, action: str) -> Place:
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
        if kind == "goal" or (kind == "milestone" and goal) or (kind == "task" and goal and milestone):
            return self.place(kind, ident, goal, milestone)
        identifier = check_id(TaskNumber if kind == "task" else TimestampId, ident, "id")
        candidates = iter([Place(self.state, "goal", id=identifier), *self._candidates("milestone", identifier)]) if kind is None else self._candidates(kind, identifier)
        match = None
        for candidate in candidates:
            candidate_goal = candidate.id if candidate.kind == "goal" else candidate.goal
            if (goal and candidate_goal != goal) or (milestone and candidate.milestone != milestone):
                continue
            self.refuse_links(candidate.file)
            if candidate.file.is_file():
                if match is not None:
                    raise StrategyError(f"item {identifier} is ambiguous; send item.goalId and item.milestoneId or target.kind as needed")
                match = candidate
        if match is None:
            raise StrategyError(f"item {identifier} not found")
        return self.place(match.kind, identifier, match.goal, match.milestone)

    def _candidates(self, kind: str, ident: str) -> Iterator[Place]:
        goals = Place(self.state, "goal")
        self.refuse_links(goals.collection)
        for goal in self.open_ids(goals):
            if kind == "milestone":
                yield Place(self.state, kind, goal, id=ident)
                continue
            milestones = Place(self.state, "milestone", goal)
            self.refuse_links(milestones.collection)
            for milestone in self.open_ids(milestones):
                yield Place(self.state, kind, goal, milestone, ident)
