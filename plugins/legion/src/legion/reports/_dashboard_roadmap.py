from dataclasses import replace
from datetime import date

from legion.console import (
    Cell,
    CellRole,
    Lines,
    ListPiece,
    Piece,
    View,
)
from legion.console._box import Box
from legion.console._box_row import BoxRow
from legion.core._strategy_models import Goal, Milestone, Task
from legion.reports._dashboard_work import count, progress
from legion.services.dashboard._models import DashboardProject, ProjectDetails
from legion.services.strategy._read import in_work


def _status(word: str) -> Cell:
    roles: dict[str, CellRole] = {"active": "running", "now": "running", "done": "done", "waiting": "owner"}
    return Cell(word, role=roles.get(word, "muted"))


def _description(text: str | None, *, preview: bool = False) -> list[Cell]:
    return [Cell(text, role="muted", line_limit=2 if preview else None)] if text else []


def _task_row(task: Task, *, preview: bool = False) -> BoxRow:
    notes = []
    if task.description and (not preview or task.status in ("active", "waiting")):
        notes = _description(f"  {task.description}", preview=preview)
    if not preview and task.waiting_on:
        notes.append(Cell(task.waiting_on, role="owner"))
    return BoxRow(Cell(f"{task.id} {task.title}"), _status(task.status), notes)


def _detail_rows(rows: list[BoxRow]) -> list[Piece]:
    return [piece for row in rows for piece in (ListPiece([], [[row.label, row.value]], right_state=True), Lines(row.notes, compact=True))]


def _milestone_detail(goal: Goal, milestone: Milestone, done: int) -> View:
    tasks = milestone.tasks or []
    tally = Cell(f"{done} of {len(tasks)}", role="running") if tasks else Cell()
    return View(
        [
            Lines([Cell("Milestone", role="muted"), Cell(milestone.title, role="strong"), *_description(milestone.description)]),
            ListPiece([], [[Cell(f"Goal · {goal.title}", role="muted"), tally]], right_state=True),
            Lines([progress(done, len(tasks))] if tasks else []),
            *_detail_rows([_task_row(task) for task in tasks]),
        ]
    )


def _goal_detail(details: ProjectDetails, goal: Goal, current: Milestone | None, goals: list[Goal], rows: list[BoxRow], label: str, done: int) -> View:
    heading = ListPiece([], [[Cell("Goal", role="muted"), Cell(label, role="muted")], [Cell(goal.title, role="strong"), Cell()]], right_state=True)
    lines: list[Cell] = _description(goal.description)
    if not details.history_problems:
        lines.append(progress(done, len(rows)))
    if details.done_milestones or details.history_problems:
        lines.append(Cell("Earlier milestones are found by the goal’s title.", role="muted"))
    lines.extend(Cell(problem, role="low") for problem in details.history_problems)
    timeline: list[BoxRow] = []
    connector = Cell("│", role="line")
    for row in rows:
        if timeline:
            timeline.append(BoxRow(connector))
        mark = "◉" if current and row.id == current.id else "●" if row.value.role == "done" else "○"
        timeline.append(BoxRow(Cell(parts=[Cell(f"{mark}  ", role=row.value.role), row.label]), row.value, row.notes))
        if current and row.id == current.id:
            for task in current.tasks or []:
                task_row = _task_row(task)
                timeline.append(replace(task_row, label=Cell(parts=[connector, Cell(f"  {task_row.label.text}")])))
    for other in goals:
        if other == goal:
            continue
        timeline.append(BoxRow(Cell(other.title, role="id"), _status(other.status), _description(other.description)))
        for milestone in other.milestones or []:
            timeline.append(BoxRow(Cell(milestone.title), _status(milestone.status), _description(milestone.description)))
            timeline.extend(_task_row(task) for task in milestone.tasks or [])
    return View([heading, Lines(lines), *_detail_rows(timeline)])


def _milestone_box(current: Milestone, row: BoxRow, done: int) -> Box:
    tasks = current.tasks or []
    active = [task for task in tasks if task.status in ("active", "waiting")]
    planned = [task for task in tasks if task.status == "planned"]
    rows = [BoxRow(Cell(count(done, "task")), _status("done"), id="done")] if done else []
    rows.extend(replace(_task_row(task, preview=True), id=f"task:{task.id}") for task in [*active, *planned[:3]])
    if len(planned) > 3:
        rows.append(BoxRow(Cell(f"{len(planned) - 3} more", role="muted"), id="more"))
    intro = [Cell(current.title, role="strong", line_limit=1), *_description(current.description, preview=True)]
    if tasks:
        intro.append(progress(done, len(tasks)))
    return Box("milestone", Cell("Current milestone"), rows, Cell(f"{done} of {len(tasks)}", role=row.value.role) if tasks else _status(current.status), row.detail, intro=intro)


def roadmap_boxes(details: ProjectDetails) -> tuple[Box, Box]:
    goals = [goal for goal in details.roadmap.goals if goal.status not in ("done", "dropped")]
    goal = in_work(goals) or next(iter(goals), None)
    no_milestone = Box("milestone", Cell("Current milestone"), [BoxRow(Cell("Not known" if details.roadmap.problems else "None", role="muted"))])
    if goal is None:
        empty = "Roadmap not available" if details.roadmap.problems else "None planned"
        return Box("goal", Cell("Goal"), [BoxRow(Cell(empty, role="muted"))]), no_milestone

    current = in_work(goal.milestones or [])
    earlier = [BoxRow(Cell(name), _status("done")) for name in details.done_milestones]
    done, later = [], []
    now = None
    current_done = 0
    for milestone in goal.milestones or []:
        if milestone.status == "dropped":
            continue
        tasks = milestone.tasks or []
        finished = sum(task.status == "done" for task in tasks)
        state = milestone.status
        if milestone == current:
            current_done = finished
            value = Cell(f"now · {finished} of {len(tasks)}" if tasks else "now", role="owner" if state == "waiting" else "running")
        else:
            value = _status(("later" if later else "next") if state == "planned" else state)
        row = BoxRow(Cell(milestone.title), value, _description(milestone.description), milestone.id, _milestone_detail(goal, milestone, finished))
        if milestone == current:
            now = row
        elif state == "done":
            done.append(row)
        else:
            later.append(row)
    timeline = [*earlier, *done, *([now] if now else []), *later]
    finished = len(earlier) + len(done)
    label = "Earlier milestones · Not known" if details.history_problems else f"{finished} of {len(timeline)} milestones done"
    detail = _goal_detail(details, goal, current, goals, timeline, label, finished)
    intro = [Cell(goal.title, role="strong", line_limit=1), *_description(goal.description, preview=True)]
    summary = [BoxRow(row.label, row.value, id=row.id, detail=row.detail) for row in timeline]
    goal_box = Box("goal", Cell("Goal"), summary, Cell(label, role="muted"), detail, intro=intro, timeline=True)
    return goal_box, _milestone_box(current, now, current_done) if current and now else no_milestone


def backlog_box(project: DashboardProject, details: ProjectDetails) -> Box:
    lines: list[str | Cell] = [Cell(f"Backlog of {project.name}", role="id")]
    rows = []
    for item in details.backlog_items:
        day = date.fromisoformat(item.id[:8])
        title = item.title + (" · planned" if item.status == "planned" else "")
        lines.extend(["", Cell(f"{title} · {day.day} {day:%b %Y}", role="id"), item.reason])
        if len(rows) < 3:
            rows.append(BoxRow(Cell(item.title), Cell(f"{day.day} {day:%b}", role="muted"), id=f"backlog:{item.id}"))
    amount = count(details.backlog, "open item")
    if details.backlog_problems:
        lines.extend([Cell("Not known", role="muted"), *(Cell(problem, role="danger") for problem in details.backlog_problems)])
    lines.insert(1, amount if rows or not details.backlog_problems else "Not known")
    if details.backlog > len(rows):
        rows.append(BoxRow(Cell(f"{details.backlog - len(rows)} more", role="muted"), id="more"))
    empty = "Not known" if details.backlog_problems else "No open items"
    badge = Cell(str(details.backlog)) if details.backlog or not details.backlog_problems else Cell()
    return Box("backlog", Cell("Backlog"), rows or [BoxRow(Cell(empty, role="muted"))], badge, View([Lines(lines)]))
