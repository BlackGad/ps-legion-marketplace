from collections.abc import Mapping, Sequence
from typing import Union, get_args

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    Section,
    View,
)
from legion.console._cell import Mark
from legion.core._strategy_models import (
    BacklogList,
    ClosedItem,
    Goal,
    GoalList,
    GoalShow,
    Milestone,
    MilestoneStage,
    NO_GOAL_TITLE,
    Task,
)


from legion.services.strategy._read import small_request_label


def _status(item: Union[Goal, Milestone, Task]) -> str:
    return f"waiting: {item.waiting_on}" if item.status == "waiting" else item.status


def _label(item: Union[Goal, Milestone, Task], name: str, *, indent: int = 0, state: str = "") -> Cell:
    marks: dict[str, Mark] = {"active": "running", "done": "done", "waiting": "waiting"}
    mark = marks.get(item.status)
    parts = [Cell(" " * indent)]
    if mark:
        parts.append(Cell(" ", mark=mark, role="running" if mark == "running" else "done" if mark == "done" else "low"))
    parts.append(Cell(name, role="title"))
    if isinstance(item, (Goal, Milestone)) and item.external is not None:
        parts.append(Cell(f" [{item.external.provider}#{item.external.id}]", role="id"))
    if item.status == "waiting":
        parts.append(Cell(f" (waiting: {item.waiting_on})", role="low"))
    elif state or item.status in ("paused", "dropped"):
        parts.append(Cell(f" ({state or item.status})", role="muted"))
    return Cell(parts=parts)


def _task_name(task: Task) -> str:
    return f"task {task.id} {task.title}"


def _closed_pieces(rows: list[ClosedItem]) -> list[Piece]:
    if not rows:
        return []
    cells = [[Cell(f"{row.title}: {row.outcome} ({row.why})"), Cell(row.date), Cell(row.kind)] for row in rows]
    return [Section("Closed"), ListPiece(["Item", "Date", "Kind"], cells)]


def _closing_lines(milestone: Milestone) -> list[str]:
    if milestone.stage is None:
        return ["    Stage not recorded"]
    stages = get_args(MilestoneStage)
    position = stages.index(milestone.stage)
    start = stages.index("Rethink")
    lines = [f"    Stage: {milestone.stage}"]
    for index, stage in enumerate(stages[start:], start):
        status = "done" if index < position else "current" if index == position else "ahead"
        lines.append(f"    {stage} ({status})")
    return lines


def _milestone_lines(milestone: Milestone, clean: bool, below: Mapping[str, Sequence[Cell]]) -> list[str | Cell]:
    lines: list[str | Cell] = [_label(milestone, milestone.title, indent=2, state="planned" if milestone.status == "planned" else "")]
    if milestone.task_counts is not None and milestone.tasks is None:
        counts = milestone.task_counts
        lines.append(f"    Tasks: {counts['done']} done, {counts['dropped']} dropped")
    tasks = milestone.tasks or []
    next_task = next((task for task in tasks if task.status == "planned"), None) if milestone.status == "active" else None
    for task in tasks:
        state = "next" if task is next_task else "planned" if task.status == "planned" else ""
        lines.append(_label(task, _task_name(task), indent=4, state=state))
        lines.extend(below.get(f"{milestone.id}/{task.id}", []))
    if milestone.status in ("active", "waiting"):
        if not tasks and clean:
            lines.append("    No tasks recorded. Ask the overseer to add one.")
        lines.extend(_closing_lines(milestone))
    elif milestone.stage is not None:
        lines.append(f"    Stage: {milestone.stage}")
    return lines


# `below` adds lines under a task, by its key.
def goal_list_view(report: GoalList, *, title: str = "Goals", below: Mapping[str, Sequence[Cell]] | None = None) -> View:
    pieces: list[Piece] = [Section(title)] if report.goals else []
    lines: list[str | Cell] = []
    ordered = set(report.goal_order)
    attached = below or {}
    current_milestones = sum(milestone.status in ("active", "waiting") for milestone in report.milestones)
    undecided_started = False
    clean = not report.problems and not report.interrupted
    for goal in report.goals:
        if goal.id not in ordered and not undecided_started:
            if lines:
                pieces.append(Lines(lines))
                lines = []
            pieces.append(Section("Not ordered"))
            undecided_started = True
        lines.append(_label(goal, goal.title, state="planned" if goal.status == "planned" else ""))
        for milestone in goal.milestones or []:
            lines.extend(_milestone_lines(milestone, clean, attached))
            current_milestones += milestone.status in ("active", "waiting")
    if current_milestones > 1:
        pieces.insert(1, Lines(["Multiple current milestones"]))
    standalone = report.milestones or report.tasks
    empty = "No open goals. Ask the overseer to add one." if not report.goals and not standalone and clean else ""
    pieces.append(Lines(lines, empty=empty))
    if standalone:
        lines = [line for milestone in report.milestones for line in _milestone_lines(milestone, clean, attached)]
        for task in report.tasks:
            lines.append(_label(task, small_request_label(task.id, task.title), indent=2, state="planned" if task.status == "planned" else ""))
            lines.extend(attached.get(f"{task.milestone_id}/{task.id}", []))
        pieces.extend([Section(NO_GOAL_TITLE), Lines(lines)])
    return View([*pieces, *_closed_pieces(report.closed)])


def goal_show_view(report: GoalShow) -> View:
    if report.goal is None:
        row = report.closed
        return View([Lines([f"{row.id} {row.kind} {row.title}: {row.outcome} ({row.why}) {row.date}"])] if row else [])
    goal = report.goal
    rows = [[Cell(milestone.title, role="title"), Cell(str(milestone.queue or "-"), role="muted"), Cell(_status(milestone))] for milestone in goal.milestones or []]
    clean = not report.problems and not report.interrupted
    empty = "No milestones recorded. Ask the overseer to add one." if clean else ""
    pieces: list[Piece] = [Section(f"{goal.title} ({_status(goal)})"), ListPiece(["Milestone", "Queue", "Status"], rows, empty, right_state=True)]
    for milestone in goal.milestones or []:
        if milestone.tasks is not None:
            tasks = [_label(task, _task_name(task)) for task in milestone.tasks]
            empty = "No tasks recorded. Ask the overseer to add one." if clean else ""
            pieces.extend([Section(f"Tasks of {milestone.title}"), Lines(tasks, empty=empty)])
    return View(pieces)


def backlog_view(report: BacklogList) -> View:
    pieces: list[Piece] = [Section("Backlog")] if report.items else []
    rows: list[list[Cell]] = []
    headers = ["Item", "Date", "Origin"]
    ordered = set(report.order)
    undecided_started = False
    for item in report.items:
        if item.id not in ordered and not undecided_started:
            if rows:
                pieces.append(ListPiece(headers, rows))
                rows = []
            pieces.append(Section("Not ordered"))
            undecided_started = True
        title = item.title
        if item.external is not None:
            title += f" [{item.external.provider}#{item.external.id}]"
        rows.append([Cell(title, role="title"), Cell(f"{item.id[:4]}-{item.id[4:6]}-{item.id[6:8]}", role="muted"), Cell(item.origin, role="id")])
    empty = "No open backlog items. Ask the overseer to park one." if not report.problems and not report.interrupted else ""
    return View([*pieces, ListPiece(headers, rows, empty), *_closed_pieces(report.closed)])
