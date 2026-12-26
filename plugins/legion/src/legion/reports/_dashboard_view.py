from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    Problem,
    Section,
    View,
)
from legion.console._cell import CellRole
from legion.reports._inbox_view import columns, count_text, letter_cells
from legion.reports._name_cells import account_cell, account_tools, activity_cell
from legion.reports._strategy_view import goal_list_view
from legion.services.dashboard._models import (
    Dashboard,
    DashboardConversation,
    DashboardProblem,
    DashboardProject,
    DashboardRun,
    ProjectDetails,
)
from legion.services.dispatch._wait import elapsed_minutes

NO_PROJECT = "No project"
_TOP = ("runs", "sessions", "guardians", "projects")
_WORDS: dict[str, tuple[str, CellRole]] = {
    "starting": ("Starting", "running"),
    "overdue": ("Overdue", "low"),
    "not_started": ("Did not start", "low"),
    "no_watcher": ("No watcher", "low"),
    "done": ("Done", "done"),
    "failed": ("Failed", "danger"),
    "stopped": ("Stopped", "low"),
    "lost": ("Lost", "danger"),
}


class _Cells:
    # The cells that the views share, with the names of one reading.
    def __init__(self, data: Dashboard) -> None:
        self.now = data.read_at
        self.guardians = {guardian.id: guardian.name for guardian in data.guardians}
        self.projects = {project.path: project.name for project in data.projects}
        accounts = [*(data.runs or []), *(item for guardian in data.guardians for item in guardian.conversations)]
        self.tools = account_tools(item.tool for item in accounts)

    def guardian(self, identifier: str) -> Cell:
        return Cell(self.guardians.get(identifier, identifier), role="guardian")

    def project(self, path: Path | None) -> Cell:
        return Cell(self.projects[path], role="id") if path is not None else Cell(NO_PROJECT, role="muted")

    def account(self, item: DashboardRun | DashboardConversation) -> Cell:
        return account_cell(item.account, item.tool, self.tools.get(item.tool)) if item.account else Cell()

    def title(self, item: DashboardConversation) -> Cell:
        return Cell(item.title or "Untitled conversation", role="title")

    def work(self, run: DashboardRun, *, indent: str = "", wide: bool = False) -> Cell:
        mark = "review" if run.review else "running"
        intent = [Cell(indent + run.intent, wide=True)] if run.intent else []
        return Cell(parts=[Cell(" ", mark=mark, role=mark), Cell(run.title, role="title")], below=intent, wide=wide)

    def state(self, run: DashboardRun) -> Cell:
        if run.state == "running":
            minutes = elapsed_minutes((self.now - run.started).total_seconds()) if run.started else 0
            return Cell(f"In progress {minutes} min", role="review") if run.review else Cell(f"Running {minutes} min", role="running")
        word, role = _WORDS[run.state]
        return Cell(word, role=role, parts=[Cell(", not closed", role="low")] if run.ended else [])


def _problems(found: Iterable[DashboardProblem]) -> list[Piece]:
    return [Problem(problem.message, problem.fix) if problem.fix else Lines([Cell(problem.message, role="danger")]) for problem in found]


def guardians_view(data: Dashboard) -> View:
    cells = _Cells(data)
    rows: dict[str, list[list[Cell]]] = defaultdict(list)
    for guardian in data.guardians:
        for item in guardian.conversations:
            rows[guardian.id] += [[cells.project(path), cells.title(item), cells.account(item), activity_cell(item.last_activity, cells.now)] for path in item.projects or [None]]
    for run in data.runs or []:
        rows[run.guardian].append([cells.project(run.project), cells.work(run), cells.account(run), cells.state(run)])
    peers = [row for group in rows.values() for row in group]
    pieces: list[Piece] = [Section("Dashboard / by Guardian"), *_problems(problem for problem in data.problems if problem.about in _TOP and problem.id is None)]
    if not rows and data.known:
        pieces.append(Lines(["Nothing is running."]))
    quiet = []
    for guardian in data.guardians:
        problems = _problems(problem for problem in data.problems if problem.id == guardian.id)
        if not rows[guardian.id] and not problems:
            quiet.append(guardian.name)
            continue
        pieces += [Section(cells.guardian(guardian.id)), ListPiece(["Project", "Work", "Account", "State"], rows[guardian.id], peers=peers), *problems]
    if quiet:
        pieces.append(Lines([Cell(f"{'Quiet' if data.known else 'Not known'}: {', '.join(quiet)}", role="muted")]))
    return View(pieces)


def _project_row(data: Dashboard, project: DashboardProject, cells: _Cells) -> list[Cell]:
    names = {run.guardian for run in data.runs or [] if run.project == project.path}
    names |= {guardian.id for guardian in data.guardians for item in guardian.conversations if project.path in item.projects}
    heading = " › ".join(filter(None, [project.goal, project.milestone]))
    below = [Cell(heading, wide=True)] if heading else []
    quiet = Cell("Not known" if project.under_work is None else "Quiet", role="muted", below=below)
    return [
        Cell(project.name, role="id"),
        Cell(" Under work", role="running", mark="running", below=below) if project.under_work else quiet,
        Cell(", ".join(sorted(cells.guardians.get(name, name) for name in names)), role="guardian"),
        Cell(count_text(project.letters), role="owner") if project.letters else Cell(),
    ]


def projects_view(data: Dashboard) -> View:
    cells = _Cells(data)
    runs = data.runs or []
    rows = []
    for project in data.projects:
        rows.append(_project_row(data, project, cells))
        rows += [[Cell(), cells.work(run, wide=True), Cell(), cells.state(run)] for run in runs if run.project == project.path]
        rows += [[Cell(), Cell(problem.message, role="danger", wide=True)] for problem in data.problems if problem.id == project.id]
    pieces: list[Piece] = [
        Section("Dashboard / by project"),
        *_problems(problem for problem in data.problems if problem.about in _TOP),
        Section("Projects"),
        ListPiece([], rows, "No projects yet. A project appears when a Guardian has read its whole context or works on it.", right_state=True),
    ]
    if problem := next((problem for problem in data.problems if problem.about == "letters"), None):
        pieces.append(Lines([Cell(f"Letters: {problem.message}", role="muted")]))
    if loose := [[cells.work(run, indent="  "), cells.guardian(run.guardian), cells.state(run)] for run in runs if run.project is None]:
        pieces += [Section(NO_PROJECT), ListPiece([], loose, right_state=True)]
    return View(pieces)


def project_view(data: Dashboard, details: ProjectDetails) -> View:
    cells = _Cells(data)
    project = next(project for project in data.projects if project.id == details.id)
    runs = [run for run in data.runs or [] if run.project == project.path]
    now = [[cells.work(run), cells.guardian(run.guardian), cells.account(run), cells.state(run)] for run in runs]
    for guardian in data.guardians:
        now += [[cells.title(item), cells.guardian(guardian.id), cells.account(item), activity_cell(item.last_activity, cells.now)] for item in guardian.conversations if project.path in item.projects]
    pieces: list[Piece] = [
        Section(f"Dashboard / {project.name}"),
        ListPiece([], [_project_row(data, project, cells)], right_state=True),
        *_problems(problem for problem in data.problems if problem.about in _TOP or problem.id == project.id),
    ]
    if now:
        pieces += [Section("Now"), ListPiece(["Work", "Guardian", "Account", "State"], now)]
    if details.roadmap.goals:
        by_task: dict[str, list[Cell]] = defaultdict(list)
        for run in runs:
            if run.task_key:
                by_task[run.task_key].append(Cell(parts=[Cell(" " * 6), cells.work(run), Cell("  "), cells.state(run)]))
        pieces += goal_list_view(details.roadmap, title="Roadmap", below=by_task).pieces
    if details.letters:
        pieces += [Section("Inbox"), ListPiece(columns(finished=False), [letter_cells(row, data.read_at, cells.guardians) for row in details.letters], right_state=True)]
    elif details.letters is None:
        pieces += [Section("Inbox"), *_problems(problem for problem in data.problems if problem.about == "letters")]
    if details.backlog:
        pieces += [Section("Backlog"), Lines([f"{details.backlog} open {'item' if details.backlog == 1 else 'items'}"])]
    return View(pieces)
