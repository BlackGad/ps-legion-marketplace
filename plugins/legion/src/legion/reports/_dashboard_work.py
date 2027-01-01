from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from pydantic import JsonValue

from legion.console import (
    Cell,
    Facts,
    Lines,
    View,
)
from legion.console._box_row import BoxRow
from legion.console._cell import CellRole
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


def progress(done: int, total: int, role: CellRole = "done") -> Cell:
    return Cell(role=role, progress=min(1.0, done / total) if total else 0.0)


def duration(run: DashboardRun, now: datetime) -> int:
    minutes = elapsed_minutes(((run.ended or now) - (run.started or run.requested)).total_seconds())
    # A run past its estimate never reads as exactly on plan.
    return max(minutes, run.expected_minutes + 1) if run.state == "overdue" and run.expected_minutes else minutes


def age_text(at: datetime, now: datetime) -> str:
    return activity_text(at, now).removeprefix("active ")


def _clock(at: datetime, now: datetime) -> str:
    return activity_text(at, now, clock=True).removeprefix("today ")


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


def _short_state(item: Work, status: Cell) -> Cell:
    if isinstance(item, DashboardConversation):
        return replace(status, text=status.text.removeprefix("active "))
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

    @property
    def compact(self) -> bool:
        return self.running >= 10

    def browser(self) -> dict[str, JsonValue]:
        return {"items": [work_id(item) for item in [*self.windows, *self.runs]], "running": self.running, "compact": self.compact}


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
            "time": plain_label(cells.now_time(run, show_kind=False)),
            "late": LATE if run.state == "overdue" else "",
            "accountColor": cells.account(run).tool_color,
        }
        if not _kind_in_state(run):
            kind = _KINDS[run.kind]
            labels.update(kindNote=kind.text, kindColor=kind.role)
        label, milestone = _task_detail(data, run.task_key, projects.get(run.project) if run.project else None)
        labels["belongsTo"] = _belongs_to(run, label, milestone)
        if run.task_key:
            labels["taskLabel"] = label.text
        if milestone:
            labels["taskMilestone"] = work_key(milestone)
        display[f"run:{run.id}"] = labels
    for need in data.needs:
        display[f"need:{need.id}"] = {"age": age_text(need.confirmed, data.read_at)}
    for letter in data.letters or []:
        display[f"letter:{letter.id}"] = {"age": age_text(datetime.fromtimestamp(letter.saved_at, UTC), data.read_at)}
    for guardian in data.guardians:
        for chat in guardian.conversations:
            value = chat_state(chat, data.read_at)
            note = cells.note(chat)
            fields: dict[str, JsonValue] = {
                "label": value.text,
                "color": "done" if value.role == "recent" else value.role,
                "note": plain_label(note) if note else "",
                "noteColor": note.role if note else None,
                "age": cells.chat_age(chat),
                "storyLine": cells.story_line(chat),
                "accountColor": cells.account(chat).tool_color,
                "storyAge": age_text(chat.story_at, data.read_at) if chat.story_at else "",
                "reasons": [{"title": title.text, "color": title.role, "items": [*items]} for title, items in cells.reasons(chat)],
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


def _belongs_to(run: DashboardRun, label: Cell, milestone: Milestone | None) -> str:
    if milestone:
        return milestone.title
    if run.task_key and run.task_key.startswith(f"{NO_MILESTONE}/"):
        return f"No milestone · {label.text}"
    return label.text


def task_rows(label: Cell, milestone: Milestone, task_id: str) -> list[Cell]:
    return [
        label,
        *([Cell(milestone.description, role="muted")] if milestone.description else []),
        *(
            line
            for task in milestone.tasks or []
            for line in (
                Cell(f"{'•' if task.id == task_id else ' '} {task.id} {task.title} · {task.status}"),
                *([Cell(task.description, role="muted")] if task.description else []),
            )
        ),
    ]


class WorkCells:
    def __init__(self, data: Dashboard, *, story_below: bool = False) -> None:
        self.data = data
        self.story_below = story_below  # The printed forms tell each story in full below the rows.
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

    def reasons(self, chat: DashboardConversation) -> list[tuple[Cell, list[str]]]:
        needs, members = self.waits(chat)
        found = []
        if needs:
            found.append((Cell("Your decision · session", role="owner"), needs))
        if members:
            found.append((Cell(count(len(members), "member"), role="running"), [f"{_KINDS[run.kind].text} · {run.title}" for run in members]))
        if not found and chat.window and chat.working is False and self.waits_unknown():
            found.append((Cell("Not known", role="muted"), []))
        return found

    # The story and every reason, for the details and the printed forms.
    def told(self, chat: DashboardConversation, *, story: bool = True) -> list[str | Cell]:
        lines: list[str | Cell] = []
        if story and chat.story and chat.story_at:
            lines.extend(["", Cell(f"Story · {age_text(chat.story_at, self.data.read_at)}", role="muted"), *chat.story.split("\n")])
        for heading_cell, waiting in self.reasons(chat):
            lines.extend(["", heading_cell, *waiting])
        return lines

    def story_line(self, chat: DashboardConversation) -> str:
        if chat.story:
            return chat.story.splitlines()[0]
        return plain_label(note) if (note := self.note(chat)) else ""

    def now_time(self, run: DashboardRun, *, show_kind: bool = True) -> Cell:
        if run.state == "overdue":
            return Cell(f"{duration(run, self.data.read_at)} min !", role="low")
        if not show_kind and run.kind is not None and run.state == "running":
            return Cell(f"{duration(run, self.data.read_at)} min", role="muted")
        label = state(run, self.data.read_at)
        return _short_state(run, label) if run.state in UNDER_WORK else label

    def now_rows(self, page: Now, *, compact: bool | None = None, guardian_page: bool = False) -> list[BoxRow]:
        short = page.compact if compact is None else compact
        rows = []
        for chat in page.windows:
            row = self.row(chat)
            name = self.names.get(self.guardian(chat), self.guardian(chat))
            title = Cell(f"{name} · {chat.title or 'Untitled conversation'}", role="guardian")
            account = self.account(chat)
            meta = Cell(parts=[Cell("runs on ", role="muted"), account, Cell(f" · {self.chat_age(chat)}", role="muted")]) if chat.account else Cell(self.chat_age(chat), role="muted")
            notes = [meta]
            line = self.story_line(chat)
            if self.story_below and chat.story:
                waiting = self.waiting(chat, story=False)
                line = plain_label(waiting) if waiting else ""
            if line:
                notes.append(Cell(line))
            if guardian_page:
                projects = [self.projects[path].name for path in chat.projects if path in self.projects]
                if projects:
                    notes.insert(0, Cell(" · ".join(projects), role="id"))
                if chat.story:
                    notes.extend(Cell(line) for line in chat.story.split("\n")[1:])
            elif chat.story and not self.story_below:
                notes.append(Cell("Read the whole story", role="hint"))
            rows.append(replace(row, label=title, notes=notes, fit_notes=False, above="line" if rows and not guardian_page else None))
        for run in page.runs:
            row = self.row(run)
            compact_run = short and run.state in UNDER_WORK
            reason = [Cell("  " + run.intent, role="muted")] if run.intent and not compact_run else []
            notes = [*reason, *([Cell(LATE, role="low")] if run.state == "overdue" else [])]
            guardian = Cell(self.names.get(run.guardian, run.guardian), role="guardian")
            account = self.account(run)
            if guardian_page:
                notes.append(Cell("  ", parts=[account]))
            value = self.now_time(run)
            if self.story_below:
                value = row.compact_value if run.ended and compact is not None and row.compact_value is not None else row.value
            rows.append(
                replace(
                    row,
                    value=value,
                    notes=notes,
                    columns=None if guardian_page else (guardian, account),
                    wrap_value=row.wrap_value if self.story_below else False,
                    above="line" if rows and run is page.runs[0] else "nothing" if compact_run else None,
                )
            )
        return rows

    def row(self, item: Work, *, details: bool = True) -> BoxRow:
        run = isinstance(item, DashboardRun)
        title = item.title if run else (item.title or "Untitled conversation")
        status = state(item, self.data.read_at) if run else chat_state(item, self.data.read_at)
        short = _short_state(item, status)
        kind = _KINDS[item.kind] if run else Cell(mark="bullet", role=status.role)
        marks = [Cell(mark=kind.mark, role=status.role if run and item.ended else kind.role), Cell(" ")] if kind.mark else []
        label = Cell(parts=[*marks, Cell(title, role="strong")])
        guardian = Cell(self.names.get(self.guardian(item), self.guardian(item)), role="guardian")
        account = self.account(item)
        meta = [guardian]
        if run and not _kind_in_state(item):
            meta = [replace(kind, mark=None), Cell(" · ", role="muted"), guardian]
        if item.account:
            if meta:
                meta.append(Cell(" · ", role="muted"))
            meta.append(account)
        told_below = not run and self.story_below and bool(item.story)
        if not run and not told_below and (age := self.chat_age(item)):
            meta.append(Cell(f" · {age}", role="muted"))
        notes = [Cell(f"  {item.intent}", role="muted")] if run and item.intent else []
        if not run and not told_below and (note := self.note(item)):
            notes.append(Cell("  ", parts=[note]))
        if meta:
            notes.append(Cell("  ", parts=meta))
        project = self.projects.get(item.project) if run and item.project else None
        return BoxRow(
            label,
            status,
            notes,
            work_id(item),
            self.detail(item, title, status, guardian, account, project) if details else None,
            project.id if details and run and item.task_key and project else "",
            compact_value=short,
            fit_notes=True,
            wrap_value=isinstance(item, DashboardRun) and item.state == "overdue",
        )

    def detail(self, item: Work, title: str, status: Cell, guardian: Cell, account: Cell, project: DashboardProject | None) -> View:
        now = self.data.read_at
        if isinstance(item, DashboardConversation):
            conversation = [Cell("Conversation", role="muted"), Cell(title, role="strong"), status, *self.told(item)]
            facts = {
                "Guardian": guardian,
                "Account": account if item.account else Cell("Not known", role="muted"),
                "Last activity": Cell(activity_text(item.last_activity, now, clock=True)),
                "Projects": Cell(", ".join(self.projects[path].name for path in item.projects) or NO_PROJECT, role="id"),
            }
            return View([Lines(conversation), Facts(facts)])
        model = item.model or DEFAULT_MODEL
        if item.effort:
            model += f", {item.effort}"
        badge = _run_badge(item)
        lines: list[str | Cell] = [Cell(parts=[_KINDS[item.kind], Cell(" · "), account, Cell(f" · {model} · "), badge]), Cell(title, role="hint")]
        if item.intent:
            lines.append(item.intent)
        began = item.started or item.requested
        active = item.state in UNDER_WORK
        expected = item.expected_minutes
        elapsed = duration(item, now)
        lines.extend(["", Cell("Progress", role="section")])
        if item.ended:
            estimate = f" · {expected} expected" if expected else " · No estimate"
            lines.append(Cell(f"Took {elapsed} min{estimate}", role="muted"))
        elif active:
            late = item.state == "overdue"
            role: CellRole = "low" if late else "running"
            estimate = f" of {expected} expected" if expected else " · No estimate"
            lines.append(Cell(f"{elapsed} min" + (" !" if late else "") + estimate, role=role))
            if expected:
                lines.append(progress(elapsed, expected, role))
        lines.extend(["", Cell(f"●  Given to {item.account} · {_clock(item.requested, now)}", role="done")])
        if item.started or active or item.ended:
            when = _clock(item.started, now) if item.started else "Not started"
            word = ("Running since" if item.started else "Starting") if active else "Started"
            start_role: CellRole = ("low" if item.state == "overdue" else "running") if active else ("done" if item.started else "muted")
            lines.append(Cell(f"{'◉' if item.started or active else '○'}  {word} · {when}", role=start_role))
        if item.ended:
            lines.append(Cell(f"●  {badge.text} · {_clock(item.ended, now)}", role=badge.role))
            if item.started:
                lines.append(Cell(f"○  {guardian.text} reads the result · next", role="muted"))
        elif active and expected:
            end = began + timedelta(minutes=expected)
            lines.append(Cell(f"○  Expected end · {_clock(end, now)}", role="muted"))
        label, milestone = _task_detail(self.data, item.task_key, project)
        facts = {"Guardian": guardian, "Belongs to": Cell(_belongs_to(item, label, milestone))}
        pieces = [Lines(lines), Facts(facts)]
        if milestone and item.task_key:
            pieces.append(Lines(["", *task_rows(label, milestone, item.task_key.partition("/")[2])]))
        if item.task_key:
            others = [other for other in self.data.runs or [] if other.id != item.id and other.project == item.project and other.task_key == item.task_key]
            if others:
                rows = [self.row(other, details=False) for other in others]
                pieces.append(Lines(["", Cell("Other runs for this task", role="muted"), *(Cell(parts=[row.label, Cell(" · "), row.value]) for row in rows)]))
        return View(pieces)
