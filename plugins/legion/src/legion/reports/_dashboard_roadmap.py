from datetime import date

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    View,
)
from legion.console._box import Box
from legion.console._box_row import BoxRow
from legion.core._strategy_models import Goal, Milestone
from legion.reports._dashboard_work import count, progress
from legion.services.dashboard._models import DashboardProject, ProjectDetails
from legion.services.strategy._read import in_work


def _status(word: str) -> Cell:
    return Cell(word, role="running" if word == "active" else "done" if word == "done" else "owner" if word == "waiting" else "muted")


def _tasks(milestone: Milestone) -> list[BoxRow]:
    return [BoxRow(Cell(f"{task.id} {task.title}"), _status(task.status), [Cell(task.waiting_on)] if task.waiting_on else [], f"task:{milestone.id}/{task.id}") for task in milestone.tasks or []]


def _task_count(milestone: Milestone) -> str:
    tasks = milestone.tasks or []
    return f"{sum(task.status == 'done' for task in tasks)} of {len(tasks)}"


def _milestone_state(milestone: Milestone) -> Cell:
    return Cell(_task_count(milestone), role="running") if milestone.status == "active" and milestone.tasks else _status(milestone.status)


def _later(goal: Goal, current: Milestone | None) -> list[Milestone]:
    return [item for item in goal.milestones or [] if item != current and item.status not in ("done", "dropped")]


def _goal_detail(details: ProjectDetails, goal: Goal, current: Milestone | None, goals: list[Goal]) -> View:
    done = [*details.done_milestones, *(item.title for item in goal.milestones or [] if item.status == "done")]
    later = _later(goal, current)
    total = len(done) + len(later) + int(current is not None)
    label = "Earlier milestones · Not known" if details.history_problems else f"{len(done)} of {total} milestones done"
    heading = ListPiece([], [[Cell("Goal", role="muted"), Cell(label, role="muted")], [Cell(goal.title, role="strong"), Cell()]], right_state=True)
    lines: list[Cell | str] = []
    if not details.history_problems:
        lines.extend([progress(len(done), total), ""])
    if details.done_milestones or details.history_problems:
        lines.append(Cell("Earlier milestones are found by the goal’s title.", role="muted"))
    lines.extend(Cell(problem, role="low") for problem in details.history_problems)
    connector = Cell("│", role="line")
    timeline: list[list[Cell]] = []
    for name in done:
        if timeline:
            timeline.append([connector, Cell()])
        timeline.append([Cell(parts=[Cell("●  ", role="done"), Cell(name, role="strong")]), _status("done")])
    if current is not None:
        if timeline:
            timeline.append([connector, Cell()])
        status = _milestone_state(current)
        timeline.append([Cell(parts=[Cell("◉  ", role=status.role), Cell(current.title, role="strong")]), status])
        timeline.extend([Cell(parts=[connector, Cell(f"  {row.label.text}")]), row.value] for row in _tasks(current))
    for index, item in enumerate(later):
        if timeline:
            timeline.append([connector, Cell()])
        status = ("later" if index else "next") if item.status == "planned" else item.status
        timeline.append([Cell(f"○  {item.title}", role="muted"), _status(status)])
    other_goals: list[Cell | str] = []
    for other in goals:
        if other != goal:
            other_goals.extend(["", Cell(f"{other.title} · {other.status}", role="id")])
            for milestone in other.milestones or []:
                other_goals.append(Cell(f"  {milestone.title} · {milestone.status}"))
                other_goals.extend(Cell(parts=[Cell(f"    {row.label.text} · "), row.value]) for row in _tasks(milestone))
    return View([heading, Lines(lines), ListPiece([], timeline, right_state=True), Lines(other_goals)])


def roadmap_boxes(details: ProjectDetails) -> list[Box]:
    goals = [goal for goal in details.roadmap.goals if goal.status not in ("done", "dropped")]
    if not goals:
        return [Box("roadmap", Cell("Roadmap"), [BoxRow(Cell("Not known", role="muted"))])] if details.roadmap.problems else []
    goal = in_work(goals) or goals[0]
    current = in_work(goal.milestones or [])
    detail = _goal_detail(details, goal, current, goals)
    boxes = []
    if current is not None:
        tasks = current.tasks or []
        bar = [progress(sum(task.status == "done" for task in tasks), len(tasks))] if tasks else []
        boxes.append(Box("milestone", Cell(current.title), _tasks(current), _milestone_state(current), detail, intro=bar))
    later = _later(goal, current)
    rows = [BoxRow(Cell(item.title), _status(item.status), id=f"next:{item.id}") for item in later]
    empty = "Not known" if details.roadmap.problems else "None planned"
    boxes.append(Box(f"goal:{goal.id}", Cell("Next milestones" if current else goal.title), rows or [BoxRow(Cell(empty, role="muted"))], Cell(str(len(rows))) if rows else Cell(), detail))
    return boxes


def backlog_box(project: DashboardProject, details: ProjectDetails) -> Box:
    lines: list[str | Cell] = [Cell(f"Backlog of {project.name}", role="id")]
    rows = []
    for item in details.backlog_items:
        day = date.fromisoformat(item.id[:8])
        title = item.title + (" · planned" if item.status == "planned" else "")
        lines.extend(["", Cell(f"{title} · {day.day} {day:%b %Y}", role="id"), item.reason])
        rows.append(BoxRow(Cell(item.title), id=f"backlog:{item.id}"))
    amount = count(len(rows), "open item")
    if details.backlog_problems:
        lines.extend([Cell("Not known", role="muted"), *(Cell(problem, role="danger") for problem in details.backlog_problems)])
    lines.insert(1, amount if rows or not details.backlog_problems else "Not known")
    empty = "Not known" if details.backlog_problems else "No open items"
    return Box("backlog", Cell("Backlog"), rows or [BoxRow(Cell(empty, role="muted"))], Cell(str(len(rows))) if rows else Cell(), View([Lines(lines)]))
