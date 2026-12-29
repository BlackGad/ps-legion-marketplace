# Reads goals, milestones, tasks, the backlog and their history from .legion/state without changing anything.
# These readers carry no tags; the guarded reads in _activity add them from the same snapshot.
# A damaged record becomes a finding in `problems`; the rest of the read stays usable.
#
# Closed items are the history files (_history.py) and the rows of the old yearly tables, Markdown table lines in
# history/backlog-<year>.md and history/goals-<year>.md, cells separated by unescaped pipes (a pipe inside a cell is written \| and a backslash \\):
#   backlog: | id | title | date | outcome | why |
#   goals:   | id | kind | title | parent | date | outcome | why | link |

import json
import os
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import (
    Any,
    Optional,
    TypeGuard,
    TypeVar,
)

from pydantic import BaseModel, ConfigDict, ValidationError

from legion.core._home import owner_path_safe
from legion.core._strategy_models import (
    BacklogItem,
    BacklogList,
    ClosedItem,
    Goal,
    GoalList,
    GoalShow,
    Milestone,
    Task,
    TIMESTAMP_ID_PATTERN,
)
from legion.services.strategy import _history

Item = TypeVar("Item", bound=BaseModel)


class StrategyError(Exception):
    pass


class FinishRefusalError(StrategyError):
    def __init__(self, title: str, identifier: str, opened: list[dict[str, str]], revision: int, paths: list[str]) -> None:
        self.paths = paths
        self.identifier = identifier
        count = len(opened)
        noun = "work item" if count == 1 else "work items"
        self.details = {
            "refused": f'"{title}" still has {count} open {noun} inside. Nothing was changed.',
            "open": opened,
            "ask": (
                "Settle running members. Then show the owner the whole list and ask whether to drop the open work, keep it for later, or leave this item open. "
                "Add work to the backlog before dropping it here."
            ),
            "revision": revision,
        }
        super().__init__(self.render())

    def render(self, tags: dict[str, str] | None = None) -> str:
        details = self.details.copy()
        ask = f"{details['ask']} Only after the owner says yes to dropping, repeat with force true, why, this revision and these tags."
        if tags is not None:
            rendered = json.dumps({**details, "ask": ask, "tags": tags}, indent=2, ensure_ascii=False)
            if len(rendered) <= 40_000:
                return rendered
        details["ask"] = f"{details['ask']} Only after the owner says yes to dropping, use goals show {self.identifier} for the tags and repeat with force true, why and this revision."
        return json.dumps(details, indent=2, ensure_ascii=False)

    def with_tags(self, tags: dict[str, str]) -> "FinishRefusalError":
        self.args = (self.render(tags),)
        return self


class StrategySummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    goal: Optional[str] = None
    milestone: Optional[str] = None
    tasks: list[str] = []
    waiting: list[str] = []
    backlog: int = 0


def state_folder(repo: Path) -> Path:
    return repo / ".legion" / "state"


def current[Item: BaseModel](items: list[Item]) -> Optional[Item]:
    # The first item that is running or waiting; the lists put ordered items first.
    return next((item for item in items if getattr(item, "status", "") in ("active", "waiting")), None)


def task_key(number: str) -> tuple[int, ...]:
    return tuple(int(part) for part in number.split("."))


# An order file holds the ids of the ordered items, each once.
def is_order(value: object) -> TypeGuard[list[str]]:
    return isinstance(value, list) and all(isinstance(entry, str) for entry in value) and len(set(value)) == len(value)


def _first_line(error: Exception) -> str:
    if isinstance(error, ValidationError):
        found = error.errors()[0]
        place = ".".join(str(part) for part in found["loc"])
        return f"{place}: {found['msg']}" if place else found["msg"]
    return str(error).splitlines()[0] if str(error) else type(error).__name__


def _cells(line: str) -> list[str]:
    cells: list[str] = []
    cell = ""
    escaped = False
    for character in line.strip()[1:]:
        if escaped:
            cell += character if character in "|\\" else "\\" + character
            escaped = False
        elif character == "\\":
            escaped = True
        elif character == "|":
            cells.append(cell.strip())
            cell = ""
        else:
            cell += character
    if cell.strip():
        cells.append(cell.strip())
    return cells


# What a scan read: every state file's bytes by relative POSIX path, and every folder (empty ones too).
@dataclass(frozen=True)
class StateFiles:
    files: dict[str, bytes]
    folders: set[str]


class _Reader:
    # With `state`, reads exactly those bytes, so a tag is never paired with bytes the reader did not get.
    # Without it, reads from disk.
    def __init__(self, repo: Path, state: StateFiles | None = None) -> None:
        self.root = state_folder(repo)
        self.problems: list[str] = []
        self.snapshot = state is not None
        self.children: dict[str, set[str]] = {}  # A folder to the names directly inside it.
        state = state or StateFiles({}, set())
        self.data = {os.path.normcase(name): data for name, data in state.files.items()}
        self.dirs = {os.path.normcase(name) for name in state.folders}
        for name in [*state.files, *state.folders]:
            parent, _, child = name.rpartition("/")
            self.children.setdefault(os.path.normcase(parent), set()).add(child)

    def _key(self, path: Path) -> str:
        return os.path.normcase(path.relative_to(self.root).as_posix())

    def _is_file(self, path: Path) -> bool:
        return self._key(path) in self.data if self.snapshot else not self._linked(path) and path.is_file()

    def _is_dir(self, path: Path) -> bool:
        return self._key(path) in self.dirs if self.snapshot else not self._linked(path) and path.is_dir()

    def _linked(self, path: Path) -> bool:
        linked = not owner_path_safe(path, self.root.parent.parent)
        if linked:
            self._problem(path, "links are not followed")
        return linked

    def _names(self, folder: Path) -> list[str]:
        if self.snapshot:
            return sorted(self.children.get(self._key(folder), ()))
        if self._linked(folder):
            return []
        try:
            return sorted(child.name for child in folder.iterdir()) if folder.is_dir() else []
        except OSError as error:
            self._problem(folder, _first_line(error))
            return []

    def _text(self, path: Path) -> str:
        return self.data[self._key(path)].decode("utf-8") if self.snapshot else path.read_text(encoding="utf-8")

    def _bytes(self, path: Path) -> bytes:
        return self.data[self._key(path)] if self.snapshot else path.read_bytes()

    def _problem(self, path: Path, text: str) -> None:
        problem = f"{path.relative_to(self.root).as_posix()}: {text}"
        if problem not in self.problems:
            self.problems.append(problem)

    def _load(self, path: Path, model: type[Item]) -> Optional[Item]:
        if not self.snapshot and self._linked(path):
            return None
        try:
            if not self._is_file(path):
                raise ValueError("the file is missing")
            return model.model_validate_json(self._text(path), context="stored")
        except (OSError, ValueError) as error:
            self._problem(path, _first_line(error))
            return None

    def _files(self, folder: Path, start: str, end: str) -> list[Path]:
        return [folder / name for name in self._names(folder) if name.startswith(start) and name.endswith(end) and self._is_file(folder / name)]

    def _order(self, path: Path) -> list[str]:
        if not self._is_file(path):
            return []
        try:
            value = json.loads(self._text(path))
        except (OSError, ValueError) as error:
            self._problem(path, _first_line(error))
            return []
        if not is_order(value):
            self._problem(path, "the order must be a list of unique ids")
            return []
        return value

    # Ordered items first, then the rest by id. Returns the items and the ids of the ordered ones.
    def _arrange(self, items: dict[str, Item], order_file: Path, key: Callable[[str], Any], *, complete: bool = False) -> tuple[list[Item], list[str]]:
        order = self._order(order_file)
        known = [identifier for identifier in order if identifier in items]
        for identifier in order:
            if identifier not in items:
                self._problem(order_file, f"the order names {identifier}, which is not an open item")
        tail = sorted((identifier for identifier in items if identifier not in known), key=key)
        if complete and tail and self._is_file(order_file):
            self._problem(order_file, f"the order does not list {', '.join(tail)}")
        return [items[identifier] for identifier in [*known, *tail]], known

    def _folders(self, folder: Path, filename: str, model: type[Item]) -> dict[str, Item]:
        found: dict[str, Item] = {}
        for name in self._names(folder):
            child = folder / name
            if not self._is_dir(child):
                continue
            item = self._load(child / filename, model)
            if item is None:
                continue
            if getattr(item, "id", None) != child.name:
                self._problem(child / filename, f"the id does not match the folder {child.name}")
                continue
            found[child.name] = item
        return found

    def goals(self) -> tuple[list[Goal], list[str]]:
        folder = self.root / "goals"
        return self._arrange(self._folders(folder, "goal.json", Goal), folder / "order.json", str)

    def has_milestone(self, goal: Goal, reference: str) -> bool:
        path = self._milestone_folder(goal) / reference / "milestone.json"
        if not self._is_file(path):
            return False
        milestone = self._load(path, Milestone)
        return milestone is not None and milestone.id == reference and milestone.goal_id == goal.id

    def _milestone_folder(self, goal: Goal) -> Path:
        return self.root / "goals" / goal.id / "milestones"

    def milestones(self, goal: Goal) -> tuple[list[Milestone], list[str]]:
        folder = self._milestone_folder(goal)
        found = {key: item for key, item in self._folders(folder, "milestone.json", Milestone).items() if self._owned(item.goal_id == goal.id, folder / key / "milestone.json", "goalId")}
        return self._arrange(found, folder / "order.json", str)

    def with_children(self, goal: Goal, *, tasks: bool = True) -> Goal:
        folder = self._milestone_folder(goal)
        milestones, order = self.milestones(goal)
        if tasks:
            milestones = [self._with_tasks(milestone, folder / milestone.id) for milestone in milestones]
        return goal.model_copy(update={"milestones": milestones, "milestone_order": order})

    def _owned(self, matches: bool, path: Path, field: str) -> bool:
        if not matches:
            self._problem(path, f"{field} does not match its parent")
        return matches

    def _with_tasks(self, milestone: Milestone, folder: Path) -> Milestone:
        tasks_folder = folder / "tasks"
        found: dict[str, Task] = {}
        for path in self._files(tasks_folder, "", ".json"):
            if path.name == "order.json":
                continue
            task = self._load(path, Task)
            if task is None:
                continue
            if task.id != path.stem:
                self._problem(path, "the number does not match the file name")
            elif self._owned(task.goal_id == milestone.goal_id and task.milestone_id == milestone.id, path, "goalId and milestoneId"):
                found[task.id] = task
        tasks, _ = self._arrange(found, tasks_folder / "order.json", task_key, complete=True)
        return milestone.model_copy(update={"tasks": tasks, "task_order": [task.id for task in tasks]})

    def backlog(self) -> tuple[list[BacklogItem], list[str]]:
        folder = self.root / "backlog"
        found: dict[str, BacklogItem] = {}
        for path in self._files(folder, "", ".json"):
            if path.name == "order.json":
                continue
            item = self._load(path, BacklogItem)
            if item is None:
                continue
            if item.id != path.stem:
                self._problem(path, "the id does not match the file name")
            else:
                found[item.id] = item
        return self._arrange(found, folder / "order.json", str)

    def closed(self, prefix: str) -> list[ClosedItem]:
        rows: list[ClosedItem] = []
        folder = self.root / "history"
        for path in self._files(folder, f"{prefix}-", ".md"):
            try:
                lines = self._text(path).splitlines()
            except (OSError, ValueError) as error:
                self._problem(path, _first_line(error))
                continue
            for number, line in enumerate(lines, 1):
                if not line.startswith("|"):
                    continue
                cells = _cells(line)
                if cells[:1] == ["id"] or all(set(cell) <= set("-: ") for cell in cells):
                    continue
                try:
                    if len(cells) != (5 if prefix == "backlog" else 8):
                        raise ValueError("not a history row")
                    if prefix == "backlog":
                        rows.append(ClosedItem(id=cells[0], kind="backlog", title=cells[1], date=cells[2], outcome=cells[3], why=cells[4]))
                    else:
                        row = {"id": cells[0], "kind": cells[1], "title": cells[2], "parent": cells[3], "date": cells[4], "outcome": cells[5], "why": cells[6]}
                        rows.append(ClosedItem.model_validate({**row, "file": None if cells[7] == "-" else f"history/{cells[7]}"}))
                except ValueError as error:
                    self._problem(path, f"line {number}: {_first_line(error)}")
        return [*rows, *self._history_files(prefix)]

    def _history_files(self, prefix: str) -> list[ClosedItem]:
        found: list[ClosedItem] = []
        for path in self._files(self.root / "history", "", ".md"):
            try:
                item = _history.read(path.name, self._bytes(path))
            except (OSError, ValueError) as error:
                self._problem(path, _first_line(error))
                continue
            if item is not None and (item.kind == "backlog") == (prefix == "backlog"):
                found.append(item)
        return found


@dataclass(frozen=True)
class MilestoneHistory:
    done: list[str]
    problems: list[str]


def milestone_history(repo: Path, roadmap: GoalList) -> dict[str, MilestoneHistory]:
    goals = [goal for goal in roadmap.goals if goal.status not in ("done", "dropped")]
    if not goals:
        return {}
    # History keeps the parent title, without its ID.
    reader = _Reader(repo)
    closed = reader.closed("goals")
    titles = Counter(goal.title for goal in roadmap.goals)
    titles.update(row.title for row in closed if row.kind == "goal")
    done: dict[str, list[str]] = defaultdict(list)
    for row in closed:
        if row.kind == "milestone" and row.outcome == "done":
            done[row.parent].append(row.title)
    return {
        goal.id: MilestoneHistory(done[goal.title], reader.problems)
        if titles[goal.title] == 1
        else MilestoneHistory([], ["More than one goal has this title. Earlier milestones are not known.", *reader.problems])
        for goal in goals
    }


def goals_list(repo: Path, all_items: bool = False, state: StateFiles | None = None) -> GoalList:
    reader = _Reader(repo, state)
    heads, order = reader.goals()
    goals = [reader.with_children(goal) for goal in heads]
    milestones = [milestone for goal in goals for milestone in goal.milestones or []]
    counts = {"goal": len(goals), "milestone": len(milestones), "task": sum(len(milestone.tasks or []) for milestone in milestones)}
    closed = reader.closed("goals") if all_items else []
    return GoalList(tags={}, interrupted=None, goals=goals, goal_order=order, counts=counts, closed=closed, problems=reader.problems)


def _queues(milestones: list[Milestone], order: list[str]) -> dict[str, str]:
    now = current(milestones)
    queues: dict[str, str] = {}
    waiting_turn = 0
    after_current = now is None
    for milestone in milestones:
        if milestone.status in ("done", "dropped"):
            queues[milestone.id] = milestone.status
        elif milestone is now:
            queues[milestone.id] = "current"
            after_current = True
        elif after_current and milestone.id in order:
            waiting_turn += 1
            queues[milestone.id] = str(waiting_turn)
        else:
            queues[milestone.id] = "-"
    return queues


def goals_show(repo: Path, reference: str, all_items: bool = False, state: StateFiles | None = None) -> GoalShow:
    reader = _Reader(repo, state)
    heads, _ = reader.goals()
    wanted = [goal for goal in heads if goal.id == reference]
    exact_milestone = False
    if not wanted:
        if re.fullmatch(TIMESTAMP_ID_PATTERN, reference):
            wanted = [goal for goal in heads if reader.has_milestone(goal, reference)]
            exact_milestone = bool(wanted)
        if not wanted:
            wanted = [goal for goal in heads if reference.lower() in goal.title.lower()]
    if len(wanted) > 1:
        raise StrategyError("milestone ID matches several goals" if exact_milestone else "title matches several goals; use an id")
    if not wanted:
        return GoalShow(tags={}, interrupted=None, goal=None, closed=_closed_match(reader, "goals", reference, all_items), counts={}, problems=reader.problems)
    goal = reader.with_children(wanted[0])
    milestones = goal.milestones or []
    now = current(milestones)
    queues = _queues(milestones, goal.milestone_order or [])
    if exact_milestone:
        milestones = [milestone for milestone in milestones if milestone.id == reference]
        goal = goal.model_copy(update={"milestone_order": [mid for mid in goal.milestone_order or [] if mid == reference]})
    shown = []
    for milestone in milestones:
        detail = milestone
        if not exact_milestone and milestone is not now:
            detail = count_finished_tasks(milestone) if milestone.status in ("done", "dropped") else milestone.model_copy(update={"tasks": None, "task_order": None})
        shown.append(detail.model_copy(update={"queue": queues[milestone.id]}))
    counts = {"milestone": len(shown), "task": sum(len(milestone.tasks or []) for milestone in shown)}
    return GoalShow(tags={}, interrupted=None, goal=goal.model_copy(update={"milestones": shown}), closed=None, counts=counts, problems=reader.problems)


def count_finished_tasks(milestone: Milestone) -> Milestone:
    if milestone.status not in ("done", "dropped") or any(task.status not in ("done", "dropped") for task in milestone.tasks or []):
        return milestone
    counts = Counter(task.status for task in milestone.tasks or [])
    return milestone.model_copy(update={"tasks": None, "task_order": None, "task_counts": {"done": counts["done"], "dropped": counts["dropped"]}})


def _closed_match(reader: _Reader, prefix: str, reference: str, all_items: bool) -> ClosedItem:
    rows = [row for row in reader.closed(prefix) if row.id == reference] if all_items else []
    if rows:
        # The newest of them: a task number can be used again. A history file is newer than a table row of its day.
        newest = max(reversed(rows), key=lambda row: (row.date, row.closed or ""))
        tied = [str(row.file) for row in rows if newest.closed and row.closed == newest.closed]
        if len(tied) > 1:
            raise StrategyError(f"item {reference} is in several history files of the same time: {', '.join(tied)}; read them")
        return newest
    raise StrategyError(f"item {reference} not found" + ("" if all_items else "; try --all"))


def backlog_list(repo: Path, all_items: bool = False, state: StateFiles | None = None) -> BacklogList:
    reader = _Reader(repo, state)
    items, order = reader.backlog()
    closed = reader.closed("backlog") if all_items else []
    return BacklogList(tags={}, interrupted=None, items=items, order=order, counts={"backlog": len(items)}, closed=closed, problems=reader.problems)


def backlog_show(repo: Path, identifier: str, all_items: bool = False, state: StateFiles | None = None) -> BacklogList:
    reader = _Reader(repo, state)
    items, order = reader.backlog()
    found = [item for item in items if item.id == identifier]
    closed = [] if found else [_closed_match(reader, "backlog", identifier, all_items)]
    return BacklogList(tags={}, interrupted=None, items=found, order=order, counts={"backlog": len(found)}, closed=closed, problems=reader.problems)


def summarize(goals: list[Goal], backlog: int) -> StrategySummary:
    head, milestone = current_roadmap(goals)
    if head is None:
        return StrategySummary(backlog=backlog)
    tasks = [task for task in (milestone.tasks or []) if task.status in ("active", "waiting")] if milestone else []
    waiting = [item.waiting_on for item in [head, milestone, *tasks] if item is not None and item.status == "waiting" and item.waiting_on]
    return StrategySummary(goal=head.title, milestone=milestone.title if milestone else None, tasks=[task.id for task in tasks], waiting=list(dict.fromkeys(waiting)), backlog=backlog)


def summary(repo: Path) -> StrategySummary:
    return summarize(goals_list(repo).goals, len(backlog_list(repo).items))


def in_work[Heading: (Goal, Milestone)](items: list[Heading]) -> Heading | None:
    return next((item for status in ("active", "waiting") for item in items if item.status == status), None)


def current_roadmap(goals: list[Goal]) -> tuple[Goal | None, Milestone | None]:
    for goal in goals:
        if goal.status == "active":
            for milestone in goal.milestones or []:
                if milestone.status == "active":
                    return goal, milestone
    goal = in_work(goals) or next((item for item in goals if item.status not in ("done", "dropped")), None)
    milestones = goal.milestones or [] if goal else []
    return goal, in_work(milestones) or next((item for item in milestones if item.status == "paused"), None)


@dataclass(frozen=True)
class StrategyHeadings:
    goals: list[Goal]
    problems: list[str]


def headings(repo: Path) -> StrategyHeadings:
    reader = _Reader(repo)
    return StrategyHeadings([reader.with_children(goal, tasks=False) for goal in reader.goals()[0]], reader.problems)
