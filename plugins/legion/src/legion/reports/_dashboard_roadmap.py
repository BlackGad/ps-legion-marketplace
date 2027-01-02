from dataclasses import dataclass

from legion.console import (
    Cell,
    CellRole,
)
from legion.console._box_row import BoxRow
from legion.core._strategy_models import (
    Goal,
    Milestone,
    NO_MILESTONE,
    Task,
)
from legion.services.dashboard._item_detail import work_key
from legion.services.dashboard._models import DashboardBacklogItem, ProjectDetails
from legion.services.strategy._read import (
    MilestoneHistory,
    current_milestone,
    small_request_label,
)

ROLES: dict[str, CellRole] = {"active": "running", "now": "running", "done": "done", "waiting": "muted", "paused": "muted", "planned": "muted", "dropped": "muted"}
NO_MILESTONES = "No milestones yet"
UNKNOWN_HISTORY = "Earlier milestones · Not known"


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
    done: int = 0
    total: int = 0


@dataclass(frozen=True)
class GoalDisplay:
    goal: Goal
    timeline: list[MilestoneStep]


@dataclass(frozen=True)
class ProjectDisplay:
    goals: list[GoalDisplay]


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


def task_heading(task: Task, milestone: Milestone | None = None) -> str:
    if task.milestone_id == NO_MILESTONE:
        return small_request_label(task.id)
    return f"Task {task.id} · {milestone.title}" if milestone else f"Task {task.id}"


def _milestone_step(milestone: Milestone, stage: str) -> MilestoneStep:
    tasks = [task for task in milestone.tasks or [] if task.status != "dropped"]
    return MilestoneStep(
        Cell(milestone.title),
        id=work_key(milestone),
        stage=stage,
        done=sum(task.status == "done" for task in tasks),
        total=len(tasks),
    )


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


def _goal(goal: Goal, current: Milestone | None, history: MilestoneHistory) -> GoalDisplay:
    timeline = [MilestoneStep(Cell(name), stage="past") for name in history.done]
    for milestone in goal.milestones or []:
        if milestone.status != "dropped":
            stage = "past" if milestone.status == "done" else "current" if milestone is current else ""
            timeline.append(_milestone_step(milestone, stage))
    timeline.sort(key=lambda step: ("past", "current", "").index(step.stage))
    return GoalDisplay(goal, timeline)


def list_badge(amount: int, problems: list[str]) -> Cell:
    return Cell(str(amount), role="muted") if amount or not problems else Cell()


def project_display(details: ProjectDetails) -> ProjectDisplay:
    opened = {goal.id: goal for goal in details.roadmap.goals if goal.id in details.milestone_history}
    first = details.goals_in_work
    rest = [goal for goal in opened.values() if goal.id not in first]
    paused = sorted((goal for goal in rest if goal.status == "paused"), key=lambda goal: goal.paused_at or "", reverse=True)
    ordered = [*(opened[key] for key in first), *paused, *(goal for goal in rest if goal.status != "paused")]
    goals = [_goal(goal, details.current_milestones.get(goal.id) or current_milestone(goal), details.milestone_history[goal.id]) for goal in ordered]
    return ProjectDisplay(goals)


def newest_backlog(details: ProjectDetails) -> list[DashboardBacklogItem]:
    # The ID starts with the UTC time the item was parked.
    return sorted(details.backlog_items, key=lambda item: item.id, reverse=True)
