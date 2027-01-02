from dataclasses import dataclass, replace
from datetime import UTC, datetime

from pydantic import JsonValue

from legion.console import (
    Cell,
)
from legion.core._strategy_models import NO_MILESTONE, Milestone
from legion.reports._name_cells import account_cell, account_tools, activity_cell
from legion.services.dashboard._item_detail import work_key
from legion.services.dashboard._models import (
    Dashboard,
    DashboardConversation,
    DashboardProject,
    DashboardRun,
)
from legion.services.dispatch._run_state import UNDER_WORK
from legion.services.dispatch._wait import elapsed_minutes
from legion.services.sessions._session import activity_text
from legion.services.strategy._read import small_request_label

type Work = DashboardRun | DashboardConversation

NO_PROJECT = "No project"
LATE = "longer than expected"
DEFAULT_MODEL = "Default of the account"
_WORDS = {
    "starting": Cell("Starting", role="running"),
    "not_started": Cell("Did not start", role="low"),
    "no_watcher": Cell("No watcher", role="low"),
    "done": Cell("Finished", role="done"),
    "failed": Cell("Failed", role="danger"),
    "stopped": Cell("Stopped", role="low"),
    "lost": Cell("Lost", role="danger"),
}
_KINDS = {
    "research": Cell("Research", role="id"),
    "plan": Cell("Plan", role="id"),
    "build": Cell("Build", mark="running", role="running"),
    "check": Cell("Check", mark="review", role="review"),
    None: Cell("Work", role="muted"),
}


def count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def heading(project: DashboardProject) -> str:
    return " › ".join(filter(None, [project.goal, project.milestone]))


def duration(run: DashboardRun, now: datetime) -> int:
    minutes = elapsed_minutes(((run.ended or now) - (run.started or run.requested)).total_seconds())
    # A run past its estimate never reads as exactly on plan.
    return max(minutes, run.expected_minutes + 1) if run.state == "overdue" and run.expected_minutes else minutes


def age_text(at: datetime, now: datetime) -> str:
    return activity_text(at, now).removeprefix("active ")


def _kind_in_state(run: DashboardRun) -> bool:
    return run.state == "running" or (run.state == "overdue" and run.started is not None and run.kind is not None)


def run_label(run: DashboardRun) -> Cell:
    if run.state in ("running", "overdue"):
        word = _KINDS[run.kind]
        if run.state == "running":
            return replace(word, mark=None)
        # Past its estimate. The colour says so, and the state names the plan.
        return Cell("Starting" if run.started is None else word.text, role="low")
    return _WORDS[run.state]


def _run_badge(run: DashboardRun) -> Cell:
    if run.state == "overdue":
        return Cell("Overdue !", role="low")
    if run.state == "running":
        return Cell("Running", role="running")
    return _WORDS[run.state]


def state(run: DashboardRun, now: datetime) -> Cell:
    label = run_label(run)
    if run.state not in ("running", "overdue"):
        return label
    planned = f", planned {run.expected_minutes} !" if run.state == "overdue" else ""
    prefix = f"{label.text} " if run.started is None or _kind_in_state(run) else ""
    return replace(label, text=f"{prefix}{duration(run, now)} min{planned}")


def chat_state(chat: DashboardConversation, now: datetime) -> Cell:
    if chat.working is None:
        return activity_cell(chat.last_activity, now)
    return Cell("Working", role="running") if chat.working else Cell("Stand by", role="muted")


def _short_state(item: DashboardRun, status: Cell) -> Cell:
    if item.ended and item.state != "done":
        return replace(status, text=status.text.lower())
    return status


def plain_label(label: Cell) -> str:
    return label.text + "".join(part.text for part in label.parts)


def work_id(item: Work) -> str:
    return f"chat:{item.session}:{item.id}" if isinstance(item, DashboardConversation) else f"run:{item.id}"


@dataclass(frozen=True)
class Now:
    windows: list[DashboardConversation]
    runs: list[DashboardRun]

    @classmethod
    def from_items(cls, items: list[Work]) -> "Now":
        return cls(
            [item for item in items if isinstance(item, DashboardConversation) and item.window],
            [item for item in items if isinstance(item, DashboardRun)],
        )

    @property
    def running(self) -> int:
        return sum(run.state in UNDER_WORK for run in self.runs)

    def browser(self) -> dict[str, JsonValue]:
        return {"items": [work_id(item) for item in [*self.windows, *self.runs]], "running": self.running}


def browser_work(data: Dashboard) -> dict[str, JsonValue]:
    display: dict[str, JsonValue] = {}
    cells = WorkCells(data)
    projects = cells.projects
    for run in data.runs or []:
        value = state(run, data.read_at)
        badge = _run_badge(run)
        labels: dict[str, JsonValue] = {
            "runKind": run.kind,
            "label": plain_label(value),
            "color": value.role,
            "state": plain_label(run_label(run)),
            "badge": badge.text,
            "badgeColor": badge.role,
            "model": run.model or DEFAULT_MODEL,
            "effort": run.effort,
            "active": run.state in UNDER_WORK,
            "elapsed": duration(run, data.read_at),
            "time": plain_label(cells.now_time(run)),
            "late": LATE if run.state == "overdue" else "",
            "lateBy": duration(run, data.read_at) - run.expected_minutes if run.state == "overdue" and run.expected_minutes else None,
            "accountColor": cells.account(run).tool_color,
        }
        label, milestone = _task_detail(data, run.task_key, projects.get(run.project) if run.project else None)
        if run.task_key:
            labels["taskLabel"] = label.text
        if milestone:
            labels["taskMilestone"] = work_key(milestone)
            # The opened run names the milestone on its own line, so it takes the task's place alone.
            labels["taskPlace"] = label.text.removeprefix(f"{milestone.title} · ")
        display[f"run:{run.id}"] = labels
    for need in data.needs:
        display[f"need:{need.id}"] = {"age": age_text(need.confirmed, data.read_at)}
    for letter in data.letters or []:
        display[f"letter:{letter.id}"] = {"age": age_text(datetime.fromtimestamp(letter.saved_at, UTC), data.read_at)}
    for guardian in data.guardians:
        for chat in guardian.conversations:
            value = chat_state(chat, data.read_at)
            fields: dict[str, JsonValue] = {
                "label": value.text,
                "color": "done" if value.role == "recent" else value.role,
                "age": cells.chat_age(chat),
                "storyLine": cells.story_line(chat),
                "accountColor": cells.account(chat).tool_color,
            }
            display[f"chat:{chat.session}:{chat.id}"] = fields
    return display


def roadmap_status(data: Dashboard, project_id: str) -> str:
    return "Roadmap not available" if any(problem.about == "project" and problem.id == project_id for problem in data.problems) else "Loading…"


def _task_detail(data: Dashboard, task_key: str | None, project: DashboardProject | None) -> tuple[Cell, Milestone | None]:
    if not task_key:
        return Cell("No milestone", role="muted"), None
    milestone_id, _, task_id = task_key.partition("/")
    details = data.project if project and data.project and data.project.id == project.id else None
    if milestone_id == NO_MILESTONE:
        task = next((task for task in details.roadmap.tasks if task.id == task_id), None) if details else None
        return Cell(small_request_label(task_id, task.title if task else None), role="id"), None
    milestones = [*details.roadmap.milestones, *(item for goal in details.roadmap.goals for item in goal.milestones or [])] if details else []
    matching = [item for item in milestones if item.id == milestone_id]
    if len(matching) > 1:
        return Cell(f"Task {task_id} · milestone ID matches several items", role="muted"), None
    if not matching:
        word = roadmap_status(data, project.id) if project and (details is None or details.roadmap.problems) else "Not known"
        return Cell(f"Task {task_id} · {word}", role="muted"), None
    (milestone,) = matching
    tasks = milestone.tasks or []
    position = next((index for index, task in enumerate(tasks, 1) if task.id == task_id), 0)
    label = f"task {position} of {len(tasks)}" if position else f"Task {task_id} not found"
    return Cell(f"{milestone.title} · {label}", role="id"), milestone


class WorkCells:
    def __init__(self, data: Dashboard) -> None:
        self.data = data
        self.names = {guardian.id: guardian.name for guardian in data.guardians}
        self.projects = {project.path: project for project in data.projects}
        self.work: list[Work] = [*(data.runs or []), *(chat for guardian in data.guardians for chat in guardian.conversations if chat.window)]
        self.owners = {work_id(chat): guardian.id for guardian in data.guardians for chat in guardian.conversations}
        self.tools = account_tools(item.tool for item in self.work)

    def guardian(self, item: Work) -> str:
        return item.guardian if isinstance(item, DashboardRun) else self.owners[work_id(item)]

    def account(self, item: Work) -> Cell:
        return account_cell(item.account, item.tool, self.tools.get(item.tool)) if item.account else Cell()

    def in_project(self, item: Work, project: DashboardProject | None) -> bool:
        if isinstance(item, DashboardRun):
            return item.project == (project.path if project else None)
        return project.path in item.projects if project else not item.projects

    # What waits, as far as Legion knows: the owner's open decisions in this session and the members of this window.
    def waits(self, chat: DashboardConversation) -> tuple[list[str], list[DashboardRun]]:
        needs = [need.text for need in self.data.needs if need.session == chat.session and not need.older]
        return needs, [run for run in self.data.runs or [] if run.id in chat.members and run.state in UNDER_WORK]

    def waits_unknown(self) -> bool:
        return not self.data.known or self.data.runs is None or any(problem.about == "sessions" for problem in self.data.problems)

    # The line below the title: the story's first line, or what the window waits for.
    def note(self, chat: DashboardConversation) -> Cell | None:
        if chat.window and chat.working is False:
            return self.waiting(chat)
        return Cell(chat.story.split("\n")[0]) if chat.story else None

    # What a window that stands by waits for.
    def waiting(self, chat: DashboardConversation, *, story: bool = True) -> Cell | None:
        if not chat.window or chat.working is not False:
            return None
        needs, members = self.waits(chat)
        if needs:
            more = len(needs) - 1 + len(members)
            return Cell("Your decision", role="owner", parts=[Cell(f" · +{more}", role="muted")] if more else [])
        if members:
            return Cell(count(len(members), "member"), role="running")
        if self.waits_unknown():
            return Cell("Not known", role="muted")
        return Cell(chat.story.split("\n")[0]) if story and chat.story else None

    # The story's age where a story stands, so it never shows without one.
    def chat_age(self, chat: DashboardConversation) -> str:
        if not chat.window:
            return ""
        return age_text(chat.story_at or chat.last_activity, self.data.read_at)

    def story_line(self, chat: DashboardConversation) -> str:
        if chat.story:
            return chat.story.splitlines()[0]
        return plain_label(note) if (note := self.note(chat)) else ""

    def now_time(self, run: DashboardRun) -> Cell:
        if run.state == "overdue":
            return Cell(f"{duration(run, self.data.read_at)} min !", role="low")
        if run.kind is not None and run.state == "running":
            return Cell(f"{duration(run, self.data.read_at)} min", role="muted")
        label = state(run, self.data.read_at)
        return _short_state(run, label) if run.state in UNDER_WORK else label
