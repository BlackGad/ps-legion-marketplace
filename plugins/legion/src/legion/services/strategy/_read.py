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
from collections.abc import (
    Callable,
    Iterable,
    Iterator,
    Sequence,
)
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from typing import (
    Any,
    Optional,
    NotRequired,
    TypedDict,
    TypeGuard,
    TypeVar,
)

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
)

from legion.core._atomic_write import retry_busy
from legion.core._home import owner_path_safe
from legion.core._strategy_models import (
    NO_GOAL,
    NO_MILESTONE,
    ArtifactOwner,
    BacklogItem,
    BacklogList,
    ClosedItem,
    Goal,
    GoalList,
    GoalShow,
    Milestone,
    Task,
    TASK_NUMBER_PATTERN,
    TIMESTAMP_ID_PATTERN,
)
from legion.services.strategy import _history
from legion.services.strategy._write_models import Place

Item = TypeVar("Item", bound=BaseModel)


# What a read of one item selected: the item, then what it stands in.
Chain = list[Goal | Milestone | Task | ClosedItem]


class StrategyError(Exception):
    pass


class FinishRefusalError(StrategyError):
    pass


class NextItem(TypedDict):
    key: str
    kind: str
    title: str
    status: str
    pauseNote: NotRequired[str]


class WaitingItem(TypedDict):
    key: str
    title: str
    waitingOn: str


# "from" is a reserved word in Python.
NextProposal = TypedDict("NextProposal", {"from": str, "items": list[NextItem], "more": int, "waiting": list[WaitingItem], "waitingMore": int})


class StrategySummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    goal: Optional[str] = None
    milestone: Optional[str] = None
    tasks: list[str] = []
    waiting: list[str] = []
    backlog: int = 0
    on_its_own: list[str] = Field(default_factory=list, serialization_alias="onItsOwn")
    next: NextProposal | None = None
    next_problem: str | None = Field(default=None, serialization_alias="nextProblem", exclude_if=lambda value: value is None)


def state_folder(repo: Path) -> Path:
    return repo / ".legion" / "state"


def small_request_label(number: str, title: str | None = None) -> str:
    return f"Small request {number}" + (f" · {title}" if title else "")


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
        self.read: dict[Path, bytes] = {}  # History files already read.
        state = state or StateFiles({}, set())
        self.data = {os.path.normcase(name): data for name, data in state.files.items()}
        self.dirs = {os.path.normcase(name) for name in state.folders}
        for name in [*state.files, *state.folders]:
            parent, _, child = name.rpartition("/")
            self.children.setdefault(os.path.normcase(parent), set()).add(child)

    def _key(self, path: Path) -> str:
        return os.path.normcase(path.relative_to(self.root).as_posix())

    def _is_file(self, path: Path) -> bool:
        return self._key(path) in self.data if self.snapshot else S_ISREG(self._mode(path))

    def _is_dir(self, path: Path) -> bool:
        return self._key(path) in self.dirs if self.snapshot else S_ISDIR(self._mode(path))

    def _mode(self, path: Path) -> int:
        try:
            if not self._linked(path):
                return path.stat().st_mode
        except (FileNotFoundError, NotADirectoryError):
            pass
        except OSError as error:
            self._problem(path, _first_line(error))
        return 0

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
            return sorted(child.name for child in folder.iterdir())
        except (FileNotFoundError, NotADirectoryError):
            return []
        except OSError as error:
            self._problem(folder, _first_line(error))
            return []

    def _text(self, path: Path) -> str:
        return self.data[self._key(path)].decode("utf-8") if self.snapshot else retry_busy(lambda: path.read_text(encoding="utf-8"))

    def _bytes(self, path: Path) -> bytes:
        if path not in self.read:
            if not self.snapshot:
                self.check_history_file(path)
            self.read[path] = self.data[self._key(path)] if self.snapshot else retry_busy(path.read_bytes)
        return self.read[path]

    def check_history_file(self, path: Path) -> None:
        if self._linked(path):
            raise ValueError("links are not followed")
        try:
            mode = path.stat().st_mode
        except (FileNotFoundError, NotADirectoryError) as error:
            raise FileNotFoundError("the file is missing or is not a regular file") from error
        if not S_ISREG(mode):
            raise ValueError("the file is missing or is not a regular file")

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

    def table_rows(self, prefix: str) -> list[ClosedItem]:
        rows: list[ClosedItem] = []
        for path in self._files(self.root / "history", f"{prefix}-", ".md"):
            try:
                lines = self._bytes(path).decode("utf-8").splitlines()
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
        return rows

    def history_files(self) -> list[Path]:
        return self._files(self.root / "history", "", ".md")

    def file_items(self, paths: Iterable[Path]) -> list[ClosedItem]:
        items: list[ClosedItem] = []
        for path in paths:
            try:
                item = _history.read(path.name, self._bytes(path))
            except (OSError, ValueError) as error:
                self._problem(path, _first_line(error))
                continue
            if item is not None:
                items.append(item)
        return items

    def closed(self, prefix: str) -> list[ClosedItem]:
        files = [item for item in self.file_items(self.history_files()) if (item.kind == "backlog") == (prefix == "backlog")]
        return [*self.table_rows(prefix), *files]


@dataclass(frozen=True)
class MilestoneHistory:
    done: list[str]
    problems: list[str]


@dataclass(frozen=True)
class HistoryFile:
    name: str
    text: str | None = None
    problem: str | None = None
    missing: bool = False


@dataclass(frozen=True)
class ClosedList:
    items: list[ClosedItem]
    problems: list[str]
    milestones: dict[str, MilestoneHistory]
    opened: HistoryFile | None


def _age(row: ClosedItem) -> tuple[str, str]:
    # A history file is newer than a table row of its day.
    return row.date, row.closed or ""


def incomplete_items(problems: Iterable[str]) -> bool:
    # The order can be wrong even when every item was read.
    return any(not problem.partition(": ")[0].endswith("/order.json") for problem in problems)


def history_outline(repo: Path, roadmap: GoalList) -> dict[str, MilestoneHistory]:
    reader = _Reader(repo)
    rows = reader.table_rows("goals")
    # Only legacy rows name parents. Read closed goals when their titles could make those rows ambiguous.
    parents = {row.parent for row in rows if row.kind == "milestone"}
    if any(goal.title in parents and goal.status not in ("done", "dropped") for goal in roadmap.goals):
        rows += reader.file_items(path for path in reader.history_files() if _history.closed_kind(path.name) in ("goal", None))
    return _milestone_history(roadmap, rows, reader.problems)


def _milestone_history(roadmap: GoalList, rows: list[ClosedItem], problems: list[str]) -> dict[str, MilestoneHistory]:
    titles = Counter(goal.title for goal in roadmap.goals)
    titles.update(row.title for row in rows if row.kind == "goal")
    done: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        if row.kind == "milestone" and row.outcome == "done":
            done[row.parent].append(row.title)
    return {
        goal.id: MilestoneHistory(done[goal.title], problems) if titles[goal.title] == 1 else MilestoneHistory([], ["More than one goal has this title. Earlier milestones are not known.", *problems])
        for goal in roadmap.goals
        if goal.status not in ("done", "dropped")
    }


# Every closed item, the newest first.
def closed_list(repo: Path, roadmap: GoalList | None = None, *, name: str | None = None) -> ClosedList:
    reader = _Reader(repo)
    items = [*reader.table_rows("goals"), *reader.table_rows("backlog"), *reader.file_items(reader.history_files())]
    milestones = _milestone_history(roadmap, items, reader.problems) if roadmap is not None else {}
    # Reversed first: of two rows of one day, the later line is the newer.
    items.reverse()
    items.sort(key=_age, reverse=True)
    opened = _open_history(reader, items, name) if name is not None else None
    return ClosedList(items, reader.problems, milestones, opened)


def _open_history(reader: _Reader, items: list[ClosedItem], name: str) -> HistoryFile:
    file = f"history/{name}"
    missing = "This file is no longer in the history."
    old_note = "This old note cannot be opened here."
    matches = [item for item in items if item.file == file]
    legacy = any(item.closed is None for item in matches)
    if not _history_name(name):
        return HistoryFile(name, problem=old_note if legacy else missing, missing=True)
    path = reader.root / file
    missing_file = not matches and not reader._is_file(path)
    problem = next((problem for problem in reader.problems if problem.startswith(file + ": ")), None)
    if not matches or problem is not None:
        if legacy and problem is not None:
            problem = f"{old_note} {problem.removeprefix(file + ': ')}"
        return HistoryFile(name, problem=problem or missing, missing=missing_file and problem is None)
    try:
        if path in reader.read:
            reader.check_history_file(path)
        data = reader._bytes(path)
        if "/" in name:
            _history.read(path.name, data)
        return HistoryFile(name, text=data.decode("utf-8"))
    except (OSError, ValueError) as error:
        message = f"{old_note} {_first_line(error)}" if legacy else f"{file}: {_first_line(error)}"
        return HistoryFile(name, problem=message, missing=isinstance(error, FileNotFoundError))


def goals_list(repo: Path, all_items: bool = False, state: StateFiles | None = None) -> GoalList:
    reader = _Reader(repo, state)
    heads, order = reader.goals()
    loaded = [reader.with_children(goal) for goal in heads]
    goals = [goal for goal in loaded if goal.id != NO_GOAL]
    own = [milestone for goal in loaded if goal.id == NO_GOAL for milestone in goal.milestones or []]
    standalone = [milestone for milestone in own if milestone.id != NO_MILESTONE]
    tasks = [task for milestone in own if milestone.id == NO_MILESTONE for task in milestone.tasks or []]
    milestones = [*standalone, *(milestone for goal in goals for milestone in goal.milestones or [])]
    counts = {"goal": len(goals), "milestone": len(milestones), "task": len(tasks) + sum(len(milestone.tasks or []) for milestone in milestones)}
    closed = reader.closed("goals") if all_items else []
    return GoalList(
        tags={},
        interrupted=None,
        goals=goals,
        goal_order=[key for key in order if key != NO_GOAL],
        milestones=standalone,
        tasks=tasks,
        counts=counts,
        closed=closed,
        problems=reader.problems,
    )


def _queues(milestones: list[Milestone], order: list[str]) -> dict[str, str]:
    queues: dict[str, str] = {}
    waiting_turn = 0
    after_current = not any(milestone.status in ("active", "waiting") for milestone in milestones)
    for milestone in milestones:
        if milestone.status in ("done", "dropped"):
            queues[milestone.id] = milestone.status
        elif milestone.status in ("active", "waiting"):
            queues[milestone.id] = "current"
            after_current = True
        elif after_current and milestone.id in order:
            waiting_turn += 1
            queues[milestone.id] = str(waiting_turn)
        else:
            queues[milestone.id] = "-"
    return queues


# A History name that stays inside the history folder.
def _history_name(name: str) -> bool:
    return name.endswith(".md") and not re.search(r"[:\\\x00-\x1f]", name) and all(part and not part.endswith((".", " ")) for part in name.split("/"))


# The full path of the item's notes file: the companion of an open item, the history file of a closed one.
def _notes(reader: _Reader, item: Goal | Milestone | Task | BacklogItem | ClosedItem) -> str | None:
    if isinstance(item, ClosedItem):
        if not item.file or not _history_name(item.file.removeprefix("history/")):
            return None
        path = reader.root / item.file
    else:
        kind = "backlog" if isinstance(item, BacklogItem) else type(item).__name__.lower()
        path = Place(reader.root, kind, getattr(item, "goal_id", ""), getattr(item, "milestone_id", ""), item.id).companion
    try:
        reader.check_history_file(path)
    except (OSError, ValueError):
        return None
    return str(path)


def goals_show(repo: Path, reference: str, all_items: bool = False, state: StateFiles | None = None) -> tuple[GoalShow, Chain]:
    reader = _Reader(repo, state)
    heads, _ = reader.goals()
    key = re.fullmatch(f"({TIMESTAMP_ID_PATTERN})/({TASK_NUMBER_PATTERN})", reference)
    milestone_id = key[1] if key else reference
    wanted = [goal for goal in heads if goal.id == reference]
    exact_milestone = False
    if not wanted:
        if re.fullmatch(TIMESTAMP_ID_PATTERN, milestone_id):
            wanted = [goal for goal in heads if (key or milestone_id != NO_MILESTONE) and reader.has_milestone(goal, milestone_id)]
            exact_milestone = bool(wanted)
        if not wanted and not key:
            wanted = [goal for goal in heads if goal.id != NO_GOAL and reference.lower() in goal.title.lower()]
    if len(wanted) > 1:
        raise StrategyError("milestone ID matches several goals" if exact_milestone else "title matches several goals; use an id")

    def filed() -> tuple[GoalShow, Chain]:
        closed = _closed_match(reader, "goals", reference, all_items)
        return GoalShow(tags={}, interrupted=None, goal=None, closed=closed, markdown=_notes(reader, closed), counts={}, problems=reader.problems), [closed]

    if not wanted:
        return filed()
    goal = reader.with_children(wanted[0])
    milestones = [milestone for milestone in goal.milestones or [] if milestone.id != NO_MILESTONE or (key and exact_milestone)]
    queues = _queues(milestones, goal.milestone_order or [])
    if exact_milestone:
        milestones = [milestone for milestone in milestones if milestone.id == milestone_id]
        if not milestones:
            return filed()
        goal = goal.model_copy(update={"milestone_order": [mid for mid in goal.milestone_order or [] if mid == milestone_id]})
    chain: Chain = [*(milestones if exact_milestone else []), goal]
    if key and exact_milestone:
        tasks = [task for task in milestones[0].tasks or [] if task.id == key[2]]
        if not tasks:
            return filed()
        milestones = [milestones[0].model_copy(update={"tasks": tasks, "task_order": [key[2]]})]
        chain = [*tasks, *chain]
    shown = []
    for milestone in milestones:
        detail = milestone
        if not exact_milestone and milestone.status not in ("active", "waiting"):
            detail = count_finished_tasks(milestone) if milestone.status in ("done", "dropped") else milestone.model_copy(update={"tasks": None, "task_order": None})
        shown.append(detail.model_copy(update={"queue": queues[milestone.id]}))
    counts = {"milestone": len(shown), "task": sum(len(milestone.tasks or []) for milestone in shown)}
    return GoalShow(tags={}, interrupted=None, goal=goal.model_copy(update={"milestones": shown}), closed=None, markdown=_notes(reader, chain[0]), counts=counts, problems=reader.problems), chain


def count_finished_tasks(milestone: Milestone) -> Milestone:
    if milestone.status not in ("done", "dropped") or any(task.status not in ("done", "dropped") for task in milestone.tasks or []):
        return milestone
    counts = Counter(task.status for task in milestone.tasks or [])
    return milestone.model_copy(update={"tasks": None, "task_order": None, "task_counts": {"done": counts["done"], "dropped": counts["dropped"]}})


def _closed_match(reader: _Reader, prefix: str, reference: str, all_items: bool) -> ClosedItem:
    rows = [row for row in reader.closed(prefix) if row.id == reference] if all_items else []
    if rows:
        # The newest of them: a task number can be used again. A history file is newer than a table row of its day.
        newest = max(reversed(rows), key=_age)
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
    return BacklogList(tags={}, interrupted=None, items=found, order=order, counts={"backlog": len(found)}, closed=closed, markdown=_notes(reader, [*found, *closed][0]), problems=reader.problems)


ArtifactUser = Goal | Milestone | Task | BacklogItem | ClosedItem


def roadmap_items(roadmap: GoalList) -> Iterator[Goal | Milestone | Task]:
    milestones = [*roadmap.milestones, *(milestone for goal in roadmap.goals for milestone in goal.milestones or [])]
    yield from roadmap.goals
    yield from milestones
    yield from roadmap.tasks
    for milestone in milestones:
        yield from milestone.tasks or []


def artifact_users(roadmap: GoalList, backlog: Sequence[BacklogItem], history: Sequence[ClosedItem]) -> dict[str, list[ArtifactUser]]:
    users: dict[str, list[ArtifactUser]] = defaultdict(list)
    for item in [*roadmap_items(roadmap), *backlog, *history]:
        for identifier in item.artifact_ids:
            users[identifier].append(item)
    return dict(users)


def project_artifact_users(repo: Path, roadmap: GoalList | None = None, backlog: BacklogList | None = None, *, excluding: str = "") -> dict[str, list[ArtifactUser]] | None:
    try:
        roadmap = roadmap if roadmap is not None else goals_list(repo)
        backlog = backlog if backlog is not None else backlog_list(repo)
        history = closed_list(repo)
    except (OSError, StrategyError):
        return None
    if roadmap.problems or backlog.problems or history.problems:
        return None
    return artifact_users(roadmap, backlog.items, [item for item in history.items if item.file != excluding])


def artifact_owner(item: ArtifactUser) -> ArtifactOwner:
    kind = item.kind if isinstance(item, ClosedItem) else "backlog" if isinstance(item, BacklogItem) else type(item).__name__.lower()
    key = item.id if isinstance(item, ClosedItem) else _work_key(item)
    return ArtifactOwner.model_validate({"kind": kind, "id": key, "title": item.title})


def _work_key(item: Goal | Milestone | Task | BacklogItem) -> str:
    return f"{item.milestone_id}/{item.id}" if isinstance(item, Task) else item.id


def _proposal_item(item: Goal | Milestone | Task | BacklogItem, pause: str | None = None) -> NextItem:
    kind = "backlog" if isinstance(item, BacklogItem) else type(item).__name__.lower()
    entry: NextItem = {"key": _work_key(item), "kind": kind, "title": item.title, "status": item.status}
    if pause:
        entry["pauseNote"] = pause
    return entry


ProposalNode = tuple[Goal | Milestone | Task, Sequence[Milestone | Task], bool]


def _proposal_branch(item: Goal | Milestone | Task, blocked: bool = False) -> Iterator[ProposalNode]:
    blocked = blocked or item.status == "waiting"
    children = (item.milestones if isinstance(item, Goal) else item.tasks if isinstance(item, Milestone) else None) or []
    opened = [child for child in children if child.status not in ("done", "dropped")]
    yield item, opened, blocked
    for child in opened:
        yield from _proposal_branch(child, blocked)


def _branch_choice(branch: list[ProposalNode]) -> tuple[tuple[int, str], NextItem] | None:
    if not any(not children and not blocked for _, children, blocked in branch):
        return None
    available = [item for item, _, blocked in branch if not blocked]
    paused = max((item for item in available if item.status == "paused"), key=lambda item: item.paused_at or "", default=None)
    if paused:
        return (2, paused.paused_at or ""), _proposal_item(available[0], paused.pause_note)
    return (int(any(item.status == "active" for item in available)), ""), _proposal_item(available[0])


def what_next(roadmap: GoalList, backlog: BacklogList, finished: Place | None = None) -> NextProposal:
    if problems := roadmap.problems + backlog.problems:
        raise StrategyError(problems[0])
    waiting: list[WaitingItem] = []
    parent: ProposalNode | None = None
    parent_ids = None
    if finished and not finished.leaves:
        parent_ids = (finished.goal, finished.milestone) if finished.kind == "task" else (None, finished.goal)

    started: list[tuple[tuple[int, str], NextItem]] = []
    planned: list[NextItem] = []
    for item in [*roadmap.goals, *roadmap.milestones, *roadmap.tasks]:
        if item.status in ("done", "dropped"):
            continue
        branch = list(_proposal_branch(item))
        for child, children, blocked in branch:
            if child.status == "waiting" and child.waiting_on:
                waiting.append({"key": _work_key(child), "title": child.title, "waitingOn": child.waiting_on})
            if not isinstance(child, Task) and parent_ids == (getattr(child, "goal_id", None), child.id):
                parent = child, children, blocked
        if choice := _branch_choice(branch):
            rank, entry = choice
            if rank[0]:
                started.append(choice)
            else:
                planned.append(entry)
    if parent is None and parent_ids is not None:
        raise StrategyError("the parent is unavailable for the proposal")
    if parent:
        item, opened, blocked = parent
        source = "parent" if blocked or opened else "finish-parent"
        items = [choice[1] for child in opened or [item] if (choice := _branch_choice(list(_proposal_branch(child, blocked))))]
    elif started:
        source, items = "started", [entry for _, entry in sorted(started, key=lambda pair: pair[0], reverse=True)]
    elif planned:
        source, items = "planned", planned
    else:
        source, items = ("backlog" if backlog.items else "none"), [_proposal_item(item) for item in backlog.items]
    limit = 5
    return {"from": source, "items": items[:limit], "more": max(len(items) - limit, 0), "waiting": waiting[:limit], "waitingMore": max(len(waiting) - limit, 0)}


def summarize(roadmap: GoalList, backlog: BacklogList) -> StrategySummary:
    head, milestone = current_roadmap(roadmap.goals)
    started = [item for item in roadmap.milestones if item.status in ("active", "waiting", "paused")]
    small = [item for item in roadmap.tasks if item.status not in ("done", "dropped")]
    on_its_own = [
        *(item.title for item in started),
        *(small_request_label(item.id, item.title) + (" (planned)" if item.status == "planned" else "") for item in small),
    ]
    tasks = [task for task in (milestone.tasks or []) if task.status in ("active", "waiting", "paused")] if milestone else []
    waiting = [item.waiting_on for item in [head, milestone, *tasks, *started, *small] if item is not None and item.status == "waiting" and item.waiting_on]
    next_problem = None
    try:
        proposal = what_next(roadmap, backlog)
    except StrategyError as error:
        proposal = None
        next_problem = str(error)
    return StrategySummary(
        goal=head.title if head else None,
        milestone=milestone.title if milestone else None,
        tasks=[task.id for task in tasks],
        waiting=list(dict.fromkeys(waiting)),
        backlog=len(backlog.items),
        on_its_own=on_its_own,
        next=proposal,
        next_problem=next_problem,
    )


def summary(repo: Path) -> StrategySummary:
    return summarize(goals_list(repo), backlog_list(repo))


def in_work[Heading: (Goal, Milestone)](items: list[Heading]) -> Heading | None:
    return next((item for status in ("active", "waiting") for item in items if item.status == status), None)


def current_roadmap(goals: list[Goal]) -> tuple[Goal | None, Milestone | None]:
    for goal in goals:
        if goal.status == "active":
            for milestone in goal.milestones or []:
                if milestone.status == "active":
                    return goal, milestone
    goal = in_work(goals) or next((item for item in goals if item.status not in ("done", "dropped")), None)
    return goal, current_milestone(goal) if goal else None


def current_milestone(goal: Goal) -> Milestone | None:
    milestones = goal.milestones or []
    return in_work(milestones) or next((item for item in milestones if item.status == "paused"), None)


@dataclass(frozen=True)
class StrategyHeadings:
    goals: list[Goal]
    milestones: list[Milestone]
    problems: list[str]


def headings(repo: Path) -> StrategyHeadings:
    reader = _Reader(repo)
    goals = []
    standalone = []
    for goal in reader.goals()[0]:
        if goal.id == NO_GOAL:
            standalone = [item for item in reader.milestones(goal)[0] if item.id != NO_MILESTONE]
        else:
            goals.append(reader.with_children(goal, tasks=False))
    return StrategyHeadings(goals, standalone, reader.problems)
