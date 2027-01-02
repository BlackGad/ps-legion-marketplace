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
from legion.services.dashboard._models import DashboardBacklogItem, ProjectDetails
from legion.services.strategy._read import (
    MilestoneHistory,
    current_milestone,
    incomplete_items,
    small_request_label,
)

ROLES: dict[str, CellRole] = {"active": "running", "now": "running", "done": "done", "waiting": "muted", "paused": "muted", "planned": "muted", "dropped": "muted"}
STAGES: dict[str, tuple[str, CellRole | None]] = {"past": ("●", None), "current": ("◉", "strong"), "": ("○", "muted")}
NO_MILESTONES = "No milestones yet"
UNKNOWN_HISTORY = "Earlier milestones · Not known"


TIMELINE_GOALS = 3
MILESTONES_SHOWN = 5
MILESTONE_IN_WORK = "Milestone in work"
CLOSING_STEPS = {
    "Rethink": "Do we need all of it, and does it fit together?",
    "Simplify": "What can go without losing anything?",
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
    top: list[Box]
    milestone: Box
    closing: dict[str, list[BoxRow]]
    milestone_states: dict[str, str]


def _description(text: str | None, *, preview: bool = False, indent: str = "") -> list[Cell]:
    return [Cell(indent + text, role="muted", line_limit=2 if preview else None)] if text else []


def _context(details: ProjectDetails, key: str) -> str:
    return f"{details.id}/goals/{key}"


def owner_words(details: ProjectDetails, key: str, *, quote: bool = False) -> Lines:
    words = details.opened_words
    if words.get("id") != key:
        return Lines([])
    if "error" in words:
        return Lines([Cell(words["error"], role="low")])
    text = f"“{words['text'].strip()}”" if quote else words["text"]
    return Lines([Cell("Your words", role="strong"), *text.split("\n")])


def closing_rows(milestone: Milestone, *, show_future: bool = False) -> list[BoxRow]:
    if milestone.id == NO_MILESTONE or milestone.status == "dropped":
        return []
    tasks = milestone.tasks or []
    stage = milestone.stage
    before_closing = milestone.status != "done" and (any(task.status not in ("done", "dropped") for task in tasks) or (not tasks and stage not in CLOSING_STEPS))
    if before_closing and not show_future:
        return [BoxRow(Cell("Closing steps", role="muted"), Cell("after the tasks", role="muted"))]
    steps = list(CLOSING_STEPS)
    current = len(steps) if milestone.status == "done" else steps.index(stage) if not before_closing and stage in steps else -1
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


def task_heading(task: Task, milestone: Milestone | None = None) -> str:
    if task.milestone_id == NO_MILESTONE:
        return small_request_label(task.id)
    return f"Task {task.id} · {milestone.title}" if milestone else f"Task {task.id}"


def _task_row(details: ProjectDetails, milestone: Milestone, task: Task, packs: PacksByItem, *, terminal: bool = True, preview: bool = False) -> BoxRow:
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
                Lines([Cell(task_heading(task, milestone), role="muted"), Cell(task.title, role="strong"), row.value]),
                Lines(row.notes, compact=True),
                Lines([task.result] if task.result else []),
                owner_words(details, key),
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
            owner_words(details, step.id),
            *pack_links(packs.get(milestone.id, [])),
            *_detail_rows([*(_task_row(details, milestone, task, packs) for task in milestone.tasks or []), *closing]),
        ]
    )


def _goal_detail(details: ProjectDetails, goal: Goal, steps: list[MilestoneStep], badge: Cell, notes: list[Cell], closing: dict[str, list[BoxRow]], packs: PacksByItem) -> list[Piece]:
    heading = ListPiece([], [[Cell("Goal", role="muted"), badge], [Cell(goal.title, role="strong"), Cell()]], right_state=True)
    pieces: list[Piece] = [heading, Lines([Cell(goal.status, role=ROLES[goal.status]), *_description(goal.description), *_description(goal.pause_note), *notes]), owner_words(details, work_key(goal))]
    for index, step in enumerate(steps):
        milestone = step.milestone
        tasks = [_task_row(details, milestone, task, packs) for task in milestone.tasks or []] if milestone else []
        rows = [step, *tasks, *closing.get(step.id, [])]
        body = _detail_rows(rows)
        continues = index < len(steps) - 1
        if continues:
            body.append(Lines([""], compact=True))
        rest = Cell("│  ", role="line") if continues else Cell("   ")
        pieces.append(Gutter(View(body), step.mark, rest))
    pieces.extend(pack_links(packs.get(goal.id, [])))
    return pieces


def _milestone_box(details: ProjectDetails, goal: Goal | None, current: Milestone, step: MilestoneStep, closing: list[BoxRow], packs: PacksByItem, *, terminal: bool) -> Box:
    tasks = current.tasks or []
    done = [task for task in tasks if task.status == "done"]
    in_work = [task for task in tasks if task.status in ("active", "waiting", "paused")]
    planned = [task for task in tasks if task.status == "planned"]
    rows = [BoxRow(Cell(f"{len(done) - 3} more done", role="muted"), id="more-done")] if len(done) > 3 else []
    for task in [*done[-3:], *in_work, *planned[:3]]:
        row = _task_row(details, current, task, packs, terminal=step.detail is not None, preview=True)
        dot = Cell("● " if task.status in ("active", "done") else "○ ", role=row.value.role, fallback=task.status)
        rows.append(replace(row, label=Cell(task.title), mark=dot, value=Cell()))
    if len(planned) > 3:
        rows.append(BoxRow(Cell(f"{len(planned) - 3} more", role="muted"), id="more"))
    intro = [Cell(current.title, role="strong", line_limit=1), *_description(current.pause_note, preview=True)]
    if current.waiting_on:
        intro.append(Cell(current.waiting_on, role="low" if current.status == "waiting" else "muted"))
    if not goal:
        intro.append(Cell(WITHOUT_A_GOAL, role="muted"))
    rows.extend(closing)
    badge = step.value
    if step.total and not _closing_now(closing):
        counts = [f"{amount} {status}" for status in ("active", "waiting", "paused") if (amount := sum(task.status == status for task in in_work))]
        badge = Cell(" · ".join([f"{step.done} of {step.total} done", *counts]), role="muted")
        if terminal:
            intro.append(badge)
            badge = Cell()
    if not terminal and step.total:
        badge = Cell(f"{step.done} of {step.total} tasks", role="muted")
    return Box(step.id, Cell(MILESTONE_IN_WORK), rows, badge, step.detail, intro=intro, context=step.context)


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


def milestone_summary(milestone: Milestone, closing: list[BoxRow]) -> str:
    # The one line under a milestone in work: its waiting reason, or its count and the task in work.
    if milestone.status == "waiting" and milestone.waiting_on:
        return milestone.waiting_on
    tasks = [task for task in milestone.tasks or [] if task.status != "dropped"]
    done = sum(task.status == "done" for task in tasks)
    summary = [f"{done} of {len(tasks)} tasks"] if tasks else []
    if tasks and done == len(tasks):
        summary.append("last checks")
    elif active := next((task for task in tasks if task.status == "active"), None):
        summary.append(f"now: {active.title}")
    elif _closing_now(closing):
        summary.append("last checks")
    return " · ".join(summary)


def _milestones_box(details: ProjectDetails, goals: dict[str, Goal], closing: dict[str, list[BoxRow]], packs: PacksByItem, *, terminal: bool) -> Box:
    rows = []
    for index, (item, running) in enumerate(details.milestones_in_work[:MILESTONES_SHOWN]):
        steps = closing[work_key(item)]
        step = _milestone_step(details, goals.get(item.goal_id), item, item.status, "current", steps, packs, terminal=terminal)
        waiting = item.status == "waiting" and item.waiting_on
        line = milestone_summary(item, steps)
        notes = [Cell("  " + line, role="low" if waiting else "muted")] if line else []
        rows.append(
            BoxRow(
                Cell(item.title, role=None if index else "strong"),
                notes=notes,
                mark=Cell("● " if running else "○ ", role="running" if running else "muted"),
                id=step.id,
                detail=step.detail,
                context=step.context,
            )
        )
    total = len(details.milestones_in_work)
    more = total - len(rows)
    footer = BoxRow(Cell(f"{more} more in Goals", role="hint"), id="more", target=f"project:{details.id}/goals") if more else None
    return Box("milestones", Cell("Milestones in work"), rows, Cell(str(total), role="muted"), footer=footer)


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
    key = work_key(goal)
    row = BoxRow(Cell(goal.title), Cell(goal.status, role=ROLES[goal.status]), pack_notes(packs.get(goal.id, [])), id=key, detail=detail, context=_context(details, key))
    return GoalDisplay(goal, steps, timeline, notes, badge, row)


def list_badge(amount: int, problems: list[str]) -> Cell:
    return Cell(str(amount), role="muted") if amount or not problems else Cell()


def newest_backlog(details: ProjectDetails) -> list[DashboardBacklogItem]:
    # The ID starts with the UTC time the item was parked.
    return sorted(details.backlog_items, key=lambda item: item.id, reverse=True)


def printed_backlog(details: ProjectDetails) -> Box:
    rows = []
    for item in newest_backlog(details)[:3]:
        day = date.fromisoformat(item.id[:8])
        rows.append(BoxRow(Cell(item.title), Cell(f"{day.day} {day:%b}", role="muted")))
    if details.backlog > len(rows):
        rows.append(BoxRow(Cell(f"{details.backlog - len(rows)} more", role="muted")))
    empty = "Not known" if details.backlog_problems else "No open items"
    badge = list_badge(details.backlog, details.backlog_problems)
    return Box("backlog", Cell("Backlog"), rows or [BoxRow(Cell(empty, role="muted"))], badge, read_failed=incomplete_items(details.backlog_problems))


def project_display(details: ProjectDetails, packs: PacksByItem, *, terminal: bool = True, printed: bool = False) -> ProjectDisplay:
    opened = {goal.id: goal for goal in details.roadmap.goals if goal.id in details.milestone_history}
    first = details.goals_in_work
    rest = [goal for goal in opened.values() if goal.id not in first]
    paused = sorted((goal for goal in rest if goal.status == "paused"), key=lambda goal: goal.paused_at or "", reverse=True)
    ordered = [*(opened[key] for key in first), *paused, *(goal for goal in rest if goal.status != "paused")]
    milestones = {work_key(item): item for item in [*details.roadmap.milestones, *(milestone for goal in ordered for milestone in goal.milestones or [])]}
    closing = {key: closing_rows(milestone) for key, milestone in milestones.items()}
    goals = [_goal(details, goal, details.current_milestones.get(goal.id) or current_milestone(goal), details.milestone_history[goal.id], closing, packs, terminal=terminal) for goal in ordered]
    shown = goals[: len(first)]
    planned = sum(goal.status == "planned" for goal in rest)
    footer = None
    own_open = sum(item.status not in ("done", "dropped") for item in [*details.roadmap.milestones, *details.roadmap.tasks])
    has_goals_page = bool(goals) or own_open
    backlog_count = count(details.backlog, "backlog item") if details.backlog and not printed else ""
    if has_goals_page or backlog_count:
        paused_name = f"Also paused: {paused[0].title}" if shown and paused else ""
        if paused_name and len(paused) > 1 and not details.roadmap.problems:
            paused_name += f" +{len(paused) - 1}"
        own = f"{WITHOUT_A_GOAL} · {own_open} open" if own_open else ""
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
            rows.append(replace(display.row, value=Cell(value, role=display.row.value.role)))
        top.append(Box("also-in-work", Cell("Also in work"), rows, Cell(str(len(rows)))))
    if not top:
        label = "Roadmap not available" if details.roadmap.problems else f"No goal in work · {len(paused)} paused · {planned} planned"
        top.append(Box("goal", Cell("Goal"), [BoxRow(Cell(label, role="muted"))]))
    top[-1] = replace(top[-1], footer=footer)

    if len(details.milestones_in_work) > 1:
        milestone = _milestones_box(details, opened, closing, packs, terminal=terminal)
    elif details.milestones_in_work:
        current, _ = details.milestones_in_work[0]
        goal = opened.get(current.goal_id)
        state = "now" if goal and current.status in ("active", "planned") else current.status
        steps = closing[work_key(current)]
        step = _milestone_step(details, goal, current, state, "current", steps, packs, terminal=terminal)
        milestone = _milestone_box(details, goal, current, step, steps, packs, terminal=terminal or printed)
    else:
        milestone = Box("milestone", Cell(MILESTONE_IN_WORK), [BoxRow(Cell("Not known" if details.roadmap.problems else "None", role="muted"))])
    states = {key: _milestone_state(milestone, closing[key], milestone.status) for key, milestone in milestones.items()} if not terminal else {}
    return ProjectDisplay(goals, top, milestone, closing if not terminal else {}, states)
