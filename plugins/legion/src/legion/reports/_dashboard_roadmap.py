from dataclasses import dataclass, field, replace
from datetime import date

from legion.console import (
    Cell,
    CellRole,
    Lines,
    ListPiece,
    View,
)
from legion.console._box import Box
from legion.console._box_row import BoxRow
from legion.console._view import Gutter, Piece
from legion.core._strategy_models import (
    NO_GOAL_TITLE,
    NO_MILESTONE_TITLE,
    Goal,
    Milestone,
    Task,
)
from legion.reports._dashboard_work import count, progress
from legion.services.dashboard._models import DashboardProject, ProjectDetails

ROLES: dict[str, CellRole] = {"active": "running", "now": "running", "done": "done", "waiting": "owner", "paused": "muted", "planned": "muted", "dropped": "muted"}
STAGES: dict[str, tuple[str, CellRole | None]] = {"past": ("●", None), "current": ("◉", "strong"), "": ("○", "muted")}
NO_MILESTONES = "No milestones yet"
UNKNOWN_HISTORY = "Earlier milestones · Not known"


# A heading for work without a parent. The views read it like a goal or a milestone.
@dataclass(frozen=True)
class OnItsOwn:
    title: str
    milestones: "list[Milestone | OnItsOwn]" = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)
    id: str = "on-its-own"
    status: str = ""
    description: str | None = None


@dataclass(frozen=True)
class OtherGoal:
    goal: Goal | OnItsOwn
    done: list[str]
    notice: str


@dataclass(frozen=True)
class MilestoneStep(BoxRow):
    stage: str = ""
    milestone: Milestone | None = None
    done: int = 0
    total: int = 0
    tally: Cell = field(default_factory=Cell)
    goal_tasks: list[Task] = field(default_factory=list)


@dataclass(frozen=True)
class ProjectDisplay:
    goal: Box
    milestone: Box
    backlog: Box
    steps: list[MilestoneStep]
    goal_notes: list[Cell]
    others: list[OtherGoal]
    current_index: int | None = None


def _description(text: str | None, *, preview: bool = False, indent: str = "") -> list[Cell]:
    return [Cell(indent + text, role="muted", line_limit=2 if preview else None)] if text else []


def _task_row(task: Task, prefix: str = "", *, preview: bool = False) -> BoxRow:
    indent = " " * (len(prefix) + 2)
    notes = _description(task.description, preview=preview, indent=indent) if not preview or task.status != "planned" else []
    if not preview and task.status == "waiting" and task.waiting_on:
        notes.append(Cell(indent + task.waiting_on, role="owner"))
    notes.extend(_description(task.pause_note, preview=preview, indent=indent))
    return BoxRow(Cell(f"{prefix}{task.id} {task.title}"), Cell(task.status, role=ROLES[task.status]), notes, id=f"task:{task.milestone_id}/{task.id}" if preview else "")


def _detail_rows(rows: list[BoxRow]) -> list[ListPiece | Lines]:
    return [piece for row in rows for piece in (ListPiece([], [[row.label, row.value]], right_state=True), Lines(row.notes, compact=True))]


def _milestone_detail(goal: Goal, step: MilestoneStep) -> View:
    milestone = step.milestone
    assert milestone is not None
    return View(
        [
            Lines([Cell("Milestone", role="muted"), Cell(milestone.title, role="strong"), *_description(milestone.description), *_description(milestone.pause_note)]),
            ListPiece([], [[Cell(f"Goal · {goal.title}", role="muted"), step.tally]], right_state=True),
            Lines([progress(step.done, step.total)] if step.total else []),
            Lines([Cell(milestone.waiting_on, role="owner")] if milestone.status == "waiting" and milestone.waiting_on else [], compact=True),
            *_detail_rows([_task_row(task) for task in milestone.tasks or []]),
        ]
    )


def _goal_detail(goal: Goal, steps: list[MilestoneStep], badge: Cell, notes: list[Cell]) -> list[Piece]:
    heading = ListPiece([], [[Cell("Goal", role="muted"), badge], [Cell(goal.title, role="strong"), Cell()]], right_state=True)
    pieces: list[Piece] = [heading, Lines([*_description(goal.description), *_description(goal.pause_note), *notes])]
    for index, step in enumerate(steps):
        rows = [step, *(_task_row(task) for task in step.goal_tasks)]
        body = _detail_rows(rows)
        continues = index < len(steps) - 1
        if continues:
            body.append(Lines([""], compact=True))
        rest = Cell("│  ", role="line") if continues else Cell("   ")
        pieces.append(Gutter(View(body), step.mark, rest))
    return pieces


def _other_goals(others: list[OtherGoal]) -> list[Piece]:
    rows: list[BoxRow] = []
    for entry in others:
        other = entry.goal
        notes = [*_description(other.description), *_description(getattr(other, "pause_note", None))]
        rows.extend([BoxRow(Cell()), BoxRow(Cell(other.title, role="id"), Cell(other.status, role="muted"), notes)])
        if entry.notice:
            rows.append(BoxRow(Cell("  " + entry.notice, role="muted")))
        rows.extend(BoxRow(Cell("  " + name), Cell("done", role="done")) for name in entry.done)
        for milestone in other.milestones or []:
            notes = _description(milestone.description, indent="    ") + _description(getattr(milestone, "pause_note", None), indent="    ")
            rows.append(BoxRow(Cell("  " + milestone.title), Cell(milestone.status, role="muted"), notes))
            rows.extend(_task_row(task, "    ") for task in milestone.tasks or [])
    return [*_detail_rows(rows)]


def _milestone_box(current: Milestone, step: MilestoneStep) -> Box:
    tasks = current.tasks or []
    active = [task for task in tasks if task.status in ("active", "waiting", "paused")]
    planned = [task for task in tasks if task.status == "planned"]
    rows = [BoxRow(Cell(count(step.done, "task")), Cell("done", role="done"), id="done")] if step.done else []
    rows.extend(_task_row(task, preview=True) for task in [*active, *planned[:3]])
    if len(planned) > 3:
        rows.append(BoxRow(Cell(f"{len(planned) - 3} more", role="muted"), id="more"))
    intro = [Cell(current.title, role="strong", line_limit=1), *_description(current.description, preview=True), *_description(current.pause_note, preview=True)]
    if step.total:
        intro.append(progress(step.done, step.total))
    return Box("milestone", Cell("Current milestone"), rows, step.tally if step.total else step.value, step.detail, intro=intro)


def project_display(project: DashboardProject, details: ProjectDetails, *, terminal: bool = True) -> ProjectDisplay:
    goal, current = details.goal, details.milestone
    backlog = _backlog_box(project, details)
    empty = Box("milestone", Cell("Current milestone"), [BoxRow(Cell("Not known" if details.roadmap.problems else "None", role="muted"))])
    others: list[OtherGoal] = []
    for other in details.roadmap.goals:
        if other is goal or other.id not in details.milestone_history:
            continue
        history = details.milestone_history[other.id]
        milestones = [item for item in other.milestones or [] if item.status != "dropped"]
        notice = UNKNOWN_HISTORY if history.problems else NO_MILESTONES if not history.done and not milestones else ""
        others.append(OtherGoal(other.model_copy(update={"milestones": milestones}), history.done, notice))
    other_count = len(others)
    standalone: list[Milestone | OnItsOwn] = [*details.roadmap.milestones]
    if details.roadmap.tasks:
        standalone.append(OnItsOwn(NO_MILESTONE_TITLE, tasks=details.roadmap.tasks))
    if standalone:
        others.append(OtherGoal(OnItsOwn(NO_GOAL_TITLE, standalone), [], ""))
    open_count = sum(item.status not in ("done", "dropped") for item in [*details.roadmap.milestones, *details.roadmap.tasks])
    footer = " · ".join([*([count(other_count, "more goal")] if other_count else []), *([f"{NO_GOAL_TITLE} · {open_count} open"] if standalone else [])])
    if not goal:
        label = "Roadmap not available" if details.roadmap.problems else "None planned"
        box = Box("goal", Cell("Goal"), [BoxRow(Cell(label, role="muted"))])
        if others:
            detail = View(_other_goals(others)) if terminal else None
            box = Box("goal", Cell("Goal"), [], detail=detail, intro=[Cell(label, role="strong")], footer=BoxRow(Cell(footer, role="muted"), id="more-goals", detail=detail))
        return ProjectDisplay(box, empty, backlog, [], [], others)
    steps = [MilestoneStep(Cell(name), Cell("done", role="done"), mark=Cell("●  ", role="done"), stage="past") for name in details.done_milestones]
    next_state = "next"
    for milestone in goal.milestones or []:
        state: str = milestone.status
        if state == "dropped":
            continue
        tasks = [task for task in milestone.tasks or [] if task.status != "dropped"]
        done = sum(task.status == "done" for task in tasks)
        stage = "past" if state == "done" else "current" if milestone is current else ""
        if milestone is current and state in ("active", "planned"):
            state = "now"
        elif state == "planned":
            state, next_state = next_state, "later"
        color = ROLES.get(state, "muted")
        tally = Cell(f"{done} of {len(tasks)}" if tasks else "", role=color)
        value = f"{state} · {tally.text}" if stage == "current" and tasks else state
        mark, name_role = STAGES[stage]
        step = MilestoneStep(
            Cell(milestone.title, role=name_role),
            Cell(value, role=color),
            [*_description(milestone.description), *_description(milestone.pause_note)],
            id=milestone.id,
            mark=Cell(mark + "  ", role=color),
            stage=stage,
            milestone=milestone,
            done=done,
            total=len(tasks),
            tally=tally,
            goal_tasks=(milestone.tasks or []) if milestone is current else [],
        )
        steps.append(replace(step, detail=_milestone_detail(goal, step)) if terminal else step)
    steps.sort(key=lambda step: ("past", "current", "").index(step.stage))
    done = sum(step.stage == "past" for step in steps)
    label = UNKNOWN_HISTORY if details.history_problems else f"{done} of {len(steps)} milestones done" if steps else ""
    badge = Cell(label, role="muted")
    title = f"{goal.title} (paused)" if goal.status == "paused" else goal.title
    intro = [Cell(title, role="strong", line_limit=1), *_description(goal.description, preview=True), *_description(goal.pause_note, preview=True)]
    notes = [progress(done, len(steps))] if steps and not details.history_problems else []
    if not steps and not details.history_problems:
        notes.append(Cell(NO_MILESTONES, role="muted"))
    if details.done_milestones or details.history_problems:
        notes.append(Cell("Earlier milestones are found by the goal’s title.", role="muted"))
    notes.extend(Cell(problem, role="low") for problem in details.history_problems)
    own = _goal_detail(goal, steps, badge, notes) if terminal else []
    detail = View([*own, *_other_goals(others)]) if terminal else None
    more = BoxRow(Cell(footer, role="muted"), id="more-goals", detail=detail, anchor=len(own)) if others else None
    goal_box = Box("goal", Cell("Goal"), [*steps] if terminal else [], badge, detail, intro=intro, timeline=True, footer=more)
    return ProjectDisplay(goal_box, _milestone_box(current, steps[done]) if current else empty, backlog, steps, notes, others, done if current else None)


def _backlog_box(project: DashboardProject, details: ProjectDetails) -> Box:
    lines: list[str | Cell] = [Cell(f"Backlog of {project.name}", role="id")]
    rows = []
    for item in details.backlog_items:
        day = date.fromisoformat(item.id[:8])
        title = item.title + (" · planned" if item.status == "planned" else "")
        lines.extend(["", Cell(title, role="id", parts=[Cell(" · "), Cell(f"{day.day} {day:%b %Y}")]), item.reason])
        if len(rows) < 3:
            rows.append(BoxRow(Cell(item.title), Cell(f"{day.day} {day:%b}", role="muted"), id=f"backlog:{item.id}"))
    lines.extend(Cell(problem, role="danger") for problem in details.backlog_problems)
    if details.backlog > len(rows):
        rows.append(BoxRow(Cell(f"{details.backlog - len(rows)} more", role="muted"), id="more"))
    empty = "Not known" if details.backlog_problems else "No open items"
    badge = Cell(str(details.backlog)) if details.backlog or not details.backlog_problems else Cell()
    lines.insert(1, count(details.backlog, "open item") if badge.text else empty)
    return Box("backlog", Cell("Backlog"), rows or [BoxRow(Cell(empty, role="muted"))], badge, View([Lines(lines)]))
