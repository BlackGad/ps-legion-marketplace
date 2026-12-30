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
    Goal,
    Milestone,
    NO_MILESTONE,
    Task,
    WITHOUT_A_GOAL,
)
from legion.reports._dashboard_artifacts import PacksByItem, pack_links, pack_notes
from legion.reports._dashboard_work import count, progress
from legion.services.dashboard._item_detail import work_key
from legion.services.dashboard._models import ProjectDetails
from legion.services.strategy._read import MilestoneHistory, current_milestone

ROLES: dict[str, CellRole] = {"active": "running", "now": "running", "done": "done", "waiting": "muted", "paused": "muted", "planned": "muted", "dropped": "muted"}
STAGES: dict[str, tuple[str, CellRole | None]] = {"past": ("●", None), "current": ("◉", "strong"), "": ("○", "muted")}
NO_MILESTONES = "No milestones yet"
UNKNOWN_HISTORY = "Earlier milestones · Not known"


TIMELINE_GOALS = 3
CLOSING_STEPS = {
    "Rethink": "Do we need all of it, and does it fit together?",
    "Simplify": "Remove what is not needed.",
    "Judge": "Fresh eyes decide if the result is good and complete.",
    "Reflect": "What did we learn for next time?",
    "Close-out": "Write down what came out.",
}


@dataclass(frozen=True)
class MilestoneStep(BoxRow):
    stage: str = ""
    milestone: Milestone | None = None
    done: int = 0
    total: int = 0
    tally: Cell = field(default_factory=Cell)


@dataclass(frozen=True)
class GoalDisplay:
    goal: Goal
    steps: list[MilestoneStep]
    timeline: list[MilestoneStep]
    notes: list[Cell]
    badge: Cell
    row: BoxRow


@dataclass(frozen=True)
class ProjectDisplay:
    goals: list[GoalDisplay]
    goals_box: Box
    top: list[Box]
    milestone: Box
    on_its_own: Box
    backlog: Box
    closing: dict[str, list[BoxRow]]
    milestone_states: dict[str, str]


def _description(text: str | None, *, preview: bool = False, indent: str = "") -> list[Cell]:
    return [Cell(indent + text, role="muted", line_limit=2 if preview else None)] if text else []


def _context(details: ProjectDetails, key: str) -> str:
    return f"{details.id}/goals/{key}"


def _words(details: ProjectDetails, key: str) -> Lines:
    words = details.opened_words
    if words.get("id") != key:
        return Lines([])
    if "error" in words:
        return Lines([Cell(words["error"], role="low")])
    return Lines([Cell("Your words", role="strong"), *words["text"].split("\n")])


def closing_rows(milestone: Milestone) -> list[BoxRow]:
    if milestone.id == NO_MILESTONE or milestone.status == "dropped":
        return []
    tasks = milestone.tasks or []
    stage = milestone.stage
    if milestone.status != "done" and (any(task.status not in ("done", "dropped") for task in tasks) or (not tasks and stage not in CLOSING_STEPS)):
        return [BoxRow(Cell("Closing steps", role="muted"), Cell("after the tasks", role="muted"))]
    steps = list(CLOSING_STEPS)
    current = len(steps) if milestone.status == "done" else steps.index(stage) if stage in steps else -1
    rows = []
    for index, (name, question) in enumerate(CLOSING_STEPS.items()):
        state = "done" if index < current else "now" if index == current else "to come"
        rows.append(BoxRow(Cell(name), Cell(state, role=ROLES.get(state, "muted")), [Cell(question, role="muted")]))
    return rows


def _closing_now(rows: list[BoxRow]) -> bool:
    return any(row.value.text == "now" for row in rows)


def _milestone_state(milestone: Milestone, rows: list[BoxRow], state: str, tally: str = "") -> str:
    if _closing_now(rows):
        closing = f"closing · {milestone.stage}"
        return f"{state} · {closing}" if state in ("paused", "waiting") else closing
    return f"{state} · {tally}" if tally else state


def _task_row(details: ProjectDetails, task: Task, packs: PacksByItem, *, terminal: bool = True, preview: bool = False) -> BoxRow:
    notes = _description(task.description, indent="  ")
    if task.status == "waiting" and task.waiting_on:
        notes.append(Cell("  " + task.waiting_on, role="muted"))
    notes.extend(_description(task.pause_note, indent="  "))
    key = work_key(task)
    linked = packs.get(f"{task.milestone_id}/{task.id}", [])
    row = BoxRow(Cell(f"{task.id} {task.title}"), Cell(task.status, role=ROLES[task.status]), notes, id=key, context=_context(details, key))
    if terminal:
        detail = View(
            [
                Lines([Cell("Task", role="muted"), Cell(task.title, role="strong")]),
                *_detail_rows([replace(row, label=Cell(task.id))]),
                Lines([task.result] if task.result else []),
                _words(details, key),
                *pack_links(linked),
            ]
        )
        row = replace(row, detail=detail)
    if preview:
        notes = [replace(note, line_limit=2) for note in notes] if task.status != "planned" else []
    return replace(row, notes=[*notes, *pack_notes(linked)])


def _detail_rows(rows: list[BoxRow]) -> list[ListPiece | Lines]:
    return [piece for row in rows for piece in (ListPiece([], [[row.label, row.value]], right_state=True, opener=row if row.detail else None), Lines(row.notes, compact=True))]


def _milestone_detail(details: ProjectDetails, goal: Goal | None, step: MilestoneStep, closing: list[BoxRow], packs: PacksByItem) -> View:
    milestone = step.milestone
    assert milestone is not None
    return View(
        [
            Lines(
                [
                    Cell("Milestone", role="muted"),
                    Cell(milestone.title, role="strong"),
                    Cell(_milestone_state(milestone, closing, milestone.status), role=step.value.role),
                    *_description(milestone.description),
                    *_description(milestone.pause_note),
                ]
            ),
            ListPiece([], [[Cell(f"Goal · {goal.title}" if goal else WITHOUT_A_GOAL, role="muted"), step.tally]], right_state=True),
            Lines([progress(step.done, step.total)] if step.total else []),
            Lines([Cell(milestone.waiting_on, role="muted")] if milestone.status == "waiting" and milestone.waiting_on else [], compact=True),
            _words(details, step.id),
            *pack_links(packs.get(milestone.id, [])),
            *_detail_rows([*(_task_row(details, task, packs) for task in milestone.tasks or []), *closing]),
        ]
    )


def _goal_detail(details: ProjectDetails, goal: Goal, steps: list[MilestoneStep], badge: Cell, notes: list[Cell], closing: dict[str, list[BoxRow]], packs: PacksByItem) -> list[Piece]:
    heading = ListPiece([], [[Cell("Goal", role="muted"), badge], [Cell(goal.title, role="strong"), Cell()]], right_state=True)
    pieces: list[Piece] = [heading, Lines([Cell(goal.status, role=ROLES[goal.status]), *_description(goal.description), *_description(goal.pause_note), *notes]), _words(details, work_key(goal))]
    for index, step in enumerate(steps):
        tasks = (step.milestone.tasks or []) if step.milestone else []
        rows = [step, *(_task_row(details, task, packs) for task in tasks), *closing.get(step.id, [])]
        body = _detail_rows(rows)
        continues = index < len(steps) - 1
        if continues:
            body.append(Lines([""], compact=True))
        rest = Cell("│  ", role="line") if continues else Cell("   ")
        pieces.append(Gutter(View(body), step.mark, rest))
    pieces.extend(pack_links(packs.get(goal.id, [])))
    return pieces


def _milestone_box(details: ProjectDetails, goal: Goal | None, current: Milestone, step: MilestoneStep, closing: list[BoxRow], packs: PacksByItem, *, browser: bool) -> Box:
    tasks = current.tasks or []
    active = [task for task in tasks if task.status in ("active", "waiting", "paused")]
    planned = [task for task in tasks if task.status == "planned"]
    rows = [BoxRow(Cell(count(step.done, "task")), Cell("done", role="done"), id="done")] if step.done else []
    for task in [*active, *planned[:3]]:
        row = _task_row(details, task, packs, terminal=step.detail is not None, preview=True)
        dot = Cell("○ " if task.status == "planned" else "● ", role=row.value.role, fallback=task.status)
        rows.append(replace(row, label=Cell(task.title), mark=dot, value=Cell()))
    if len(planned) > 3:
        rows.append(BoxRow(Cell(f"{len(planned) - 3} more", role="muted"), id="more"))
    intro = [Cell(current.title, role="strong", line_limit=1), *_description(current.description, preview=True), *_description(current.pause_note, preview=True)]
    intro.append(Cell(f"Goal · {goal.title}" if goal else WITHOUT_A_GOAL, role="muted"))
    if current.waiting_on:
        intro.append(Cell(current.waiting_on, role="muted"))
    intro.extend(pack_notes(packs.get(current.id, [])))
    rows.extend(closing)
    if details.more_milestones:
        rows.append(BoxRow(Cell(f"{details.more_milestones} more in work", role="muted")))
    badge = step.value if _closing_now(closing) or not step.total else step.tally
    if browser and step.total and not _closing_now(closing):
        tally = f"{step.done} of {step.total} done"
        badge = Cell(f"{tally} · {len(active)} active" if active else tally, role="muted")
    return Box(step.id, Cell("Current milestone"), rows, badge, step.detail, intro=intro, context=step.context)


def _milestone_step(details: ProjectDetails, goal: Goal | None, milestone: Milestone, state: str, stage: str, closing: list[BoxRow], packs: PacksByItem, *, terminal: bool) -> MilestoneStep:
    tasks = [task for task in milestone.tasks or [] if task.status != "dropped"]
    done = sum(task.status == "done" for task in tasks)
    color = ROLES.get(state, "muted")
    tally = Cell(f"{done} of {len(tasks)}" if tasks else "", role=color)
    mark, name_role = STAGES[stage]
    key = work_key(milestone)
    notes = (
        _description(milestone.result)
        if state == "dropped"
        else [
            *_description(milestone.description),
            *_description(milestone.pause_note),
            *([Cell(milestone.waiting_on, role="muted")] if milestone.waiting_on else []),
            *pack_notes(packs.get(milestone.id, [])),
        ]
    )
    step = MilestoneStep(
        Cell(milestone.title, role=name_role if goal else None),
        Cell(_milestone_state(milestone, closing, state, tally.text if not goal or stage == "current" else ""), role=color),
        notes,
        id=key,
        context=_context(details, key),
        mark=Cell(mark + "  ", role=color),
        stage=stage,
        milestone=milestone if terminal and state != "dropped" else None,
        done=done,
        total=len(tasks),
        tally=tally,
    )
    return replace(step, detail=_milestone_detail(details, goal, step, closing, packs)) if step.milestone else step


def _goal(details: ProjectDetails, goal: Goal, current: Milestone | None, history: MilestoneHistory, closing: dict[str, list[BoxRow]], packs: PacksByItem, *, terminal: bool) -> GoalDisplay:
    steps = [MilestoneStep(Cell(name), Cell("done", role="done"), mark=Cell("●  ", role="done"), stage="past") for name in history.done]
    next_state = "next"
    for milestone in goal.milestones or []:
        state: str = milestone.status
        stage = "past" if state == "done" else "current" if milestone is current else ""
        if milestone is current and state in ("active", "planned"):
            state = "now"
        elif state == "planned":
            state, next_state = next_state, "later"
        steps.append(_milestone_step(details, goal, milestone, state, stage, closing[work_key(milestone)], packs, terminal=terminal))
    steps.sort(key=lambda step: ("past", "current", "").index(step.stage))
    timeline = [step for step in steps if step.value.text != "dropped"]
    done = sum(step.stage == "past" for step in timeline)
    label = UNKNOWN_HISTORY if history.problems else f"{done} of {len(timeline)} milestones done" if timeline else ""
    badge = Cell(label, role="muted")
    notes = [progress(done, len(timeline))] if timeline and not history.problems else []
    if not steps and not history.problems:
        notes.append(Cell(NO_MILESTONES, role="muted"))
    notes.extend(Cell(problem, role="low") for problem in history.problems)
    if goal.waiting_on:
        notes.insert(0, Cell(goal.waiting_on, role="muted"))
    detail = View(_goal_detail(details, goal, steps, badge, notes, closing, packs)) if terminal else None
    location = next((step for step in timeline if step.stage != "past"), None)
    where = f"{location.label.text} · {location.value.text if _closing_now(closing.get(location.id, [])) else location.tally.text or location.value.text}" if location else ""
    summary = [*_description(goal.description, preview=True), *_description(goal.pause_note, preview=True), *_description(goal.waiting_on, preview=True)]
    if where or badge.text:
        summary.append(Cell(" · ".join(filter(None, [where, badge.text])), role="muted"))
    summary.extend(pack_notes(packs.get(goal.id, [])))
    state = f"paused · {goal.paused_at[:10]}" if goal.paused_at else goal.status
    key = work_key(goal)
    row = BoxRow(Cell(goal.title), Cell(state, role=ROLES[goal.status]), summary, id=key, detail=detail, context=_context(details, key))
    return GoalDisplay(goal, steps, timeline, notes, badge, row)


def list_badge(amount: int, problems: list[str]) -> Cell:
    return Cell(str(amount), role="muted") if amount or not problems else Cell()


def _on_its_own(details: ProjectDetails, closing: dict[str, list[BoxRow]], packs: PacksByItem, *, terminal: bool) -> Box:
    rows = []
    for milestone in details.roadmap.milestones:
        if milestone.status in ("done", "dropped"):
            continue
        step = _milestone_step(details, None, milestone, milestone.status, "", closing[work_key(milestone)], packs, terminal=terminal)
        notes = [replace(note, line_limit=2) for note in step.notes]
        rows.append(BoxRow(Cell(f"milestone · {milestone.title}"), step.value, notes, id=step.id, detail=step.detail, context=step.context))
    for task in details.roadmap.tasks:
        if task.status in ("done", "dropped"):
            continue
        row = _task_row(details, task, packs, terminal=terminal)
        notes = [replace(note, text=note.text.lstrip(), line_limit=2) for note in row.notes]
        rows.append(replace(row, label=Cell(f"task · {task.title}"), notes=notes))
    return Box("on-its-own", Cell(WITHOUT_A_GOAL), rows or [BoxRow(Cell("Not known" if details.roadmap.problems else "No open items", role="muted"))], list_badge(len(rows), details.roadmap.problems))


def _backlog_box(details: ProjectDetails, packs: PacksByItem, *, terminal: bool, preview: bool) -> Box:
    rows = []
    items = details.backlog_items[:3] if preview else details.backlog_items
    for item in items:
        day = date.fromisoformat(item.id[:8])
        linked = packs.get(item.id, [])
        detail = (
            View([Lines([Cell("Backlog", role="muted"), Cell(item.title, role="strong"), Cell(f"{day.day} {day:%b %Y}", role="muted")]), *pack_links(linked), Lines([item.reason])])
            if terminal
            else None
        )
        notes = [] if preview else _description(item.reason, preview=True)
        rows.append(BoxRow(Cell(item.title), Cell(f"{day.day} {day:%b}", role="muted"), [*notes, *pack_notes(linked)], id=f"backlog:{item.id}", detail=detail))
    if preview and details.backlog > len(rows):
        rows.append(BoxRow(Cell(f"{details.backlog - len(rows)} more", role="muted")))
    empty = "Not known" if details.backlog_problems else "No open items"
    badge = list_badge(details.backlog, details.backlog_problems)
    return Box("backlog", Cell("Backlog"), rows or [BoxRow(Cell(empty, role="muted"))], badge)


def project_display(details: ProjectDetails, packs: PacksByItem, *, terminal: bool = True, printed: bool = False) -> ProjectDisplay:
    opened = {goal.id: goal for goal in details.roadmap.goals if goal.id in details.milestone_history}
    first = details.goals_in_work
    rest = [goal for goal in opened.values() if goal.id not in first]
    paused = sorted((goal for goal in rest if goal.status == "paused"), key=lambda goal: goal.paused_at or "", reverse=True)
    ordered = [*(opened[key] for key in first), *paused, *(goal for goal in rest if goal.status != "paused")]
    milestones = {work_key(item): item for item in [*details.roadmap.milestones, *(milestone for goal in ordered for milestone in goal.milestones or [])]}
    closing = {key: closing_rows(milestone) for key, milestone in milestones.items()}
    goals = [_goal(details, goal, details.current_milestones.get(goal.id) or current_milestone(goal), details.milestone_history[goal.id], closing, packs, terminal=terminal) for goal in ordered]
    standalone = _on_its_own(details, closing, packs, terminal=terminal)
    shown = goals[: len(first)]
    planned = sum(goal.status == "planned" for goal in rest)
    footer = None
    own_open = standalone.badge.text not in ("", "0")
    has_goals_page = bool(goals) or own_open
    backlog_count = count(details.backlog, "backlog item") if details.backlog and not printed else ""
    if has_goals_page or backlog_count:
        paused_name = f"Also paused: {paused[0].title}" if shown and paused else ""
        if paused_name and len(paused) > 1 and not details.roadmap.problems:
            paused_name += f" +{len(paused) - 1}"
        own = f"{WITHOUT_A_GOAL} · {standalone.badge.text} open" if own_open else ""
        words = " · ".join(filter(None, [backlog_count, paused_name, count(planned, "more goal") if shown and planned else "", own]))
        if words or not printed:
            page = "goals" if has_goals_page else "backlog"
            footer = BoxRow(Cell(words or "All goals", role="muted"), id="more-goals", target=f"project:{details.id}/{page}" if not printed else "")

    top = []
    single = len(shown) == 1
    for display in shown[:TIMELINE_GOALS]:
        goal = display.goal
        label = goal.title if goal.status == "active" else f"{goal.title} ({goal.status})"
        intro = []
        if single:
            intro = [
                Cell(label, role="strong", line_limit=1),
                *_description(goal.description, preview=True),
                *_description(goal.pause_note, preview=True),
                *_description(goal.waiting_on, preview=True),
            ]
        intro.extend(pack_notes(packs.get(goal.id, [])))
        timeline = display.timeline
        rows: list[BoxRow] = [*timeline] if timeline else [BoxRow(Cell(NO_MILESTONES, role="muted"))]
        top.append(Box(work_key(goal), Cell("Goal" if single else label), rows, display.badge, display.row.detail, intro=intro, timeline=bool(timeline), context=display.row.context))
    if extra := shown[TIMELINE_GOALS:]:
        rows = []
        for display in extra:
            step = next((step for step in display.steps if step.stage == "current"), None)
            value = display.goal.status
            if step:
                state = step.tally.text if step.value.text.startswith("now") and step.tally.text else step.value.text
                value = f"{step.label.text} · {state}"
            rows.append(replace(display.row, value=Cell(value, role=display.row.value.role), notes=pack_notes(packs.get(display.goal.id, []))))
        top.append(Box("also-in-work", Cell("Also in work"), rows, Cell(str(len(rows)))))
    if not top:
        label = "Roadmap not available" if details.roadmap.problems else f"No goal in work · {len(paused)} paused · {planned} planned"
        top.append(Box("goal", Cell("Goal"), [BoxRow(Cell(label, role="muted"))]))
    top[-1] = replace(top[-1], footer=footer)

    current = details.milestone
    if current:
        goal = opened.get(current.goal_id)
        state = "now" if goal and current.status in ("active", "planned") else current.status
        steps = closing[work_key(current)]
        step = _milestone_step(details, goal, current, state, "current", steps, packs, terminal=terminal)
        milestone = _milestone_box(details, goal, current, step, steps, packs, browser=not terminal and not printed)
    else:
        milestone = Box("milestone", Cell("Current milestone"), [BoxRow(Cell("Not known" if details.roadmap.problems else "None", role="muted"))])
    rows = [goal.row for goal in goals]
    empty = "Not known" if details.roadmap.problems else "No open goals"
    goals_box = Box("goals", Cell("Goals"), rows or [BoxRow(Cell(empty, role="muted"))], list_badge(len(rows), details.roadmap.problems))
    states = {key: _milestone_state(milestone, closing[key], milestone.status) for key, milestone in milestones.items()} if not terminal else {}
    return ProjectDisplay(goals, goals_box, top, milestone, standalone, _backlog_box(details, packs, terminal=terminal, preview=printed), closing if not terminal else {}, states)
