from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    Problem,
    View,
)
from legion.console._box import Box
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.console._page_entry import PageEntry
from legion.console._widget_book import WidgetBook
from legion.reports._dashboard_roadmap import project_display
from legion.reports._dashboard_work import (
    NO_PROJECT,
    Work,
    WorkCells,
    count,
    heading,
    roadmap_status,
)
from legion.reports._inbox_view import count_text
from legion.reports._name_cells import activity_cell
from legion.services.dashboard._models import (
    Dashboard,
    DashboardGuardian,
    DashboardLetter,
    DashboardProblem,
    DashboardProject,
    DashboardRun,
)
from legion.services.dispatch._run_state import UNDER_WORK
from legion.services.sessions._session import activity_text

type Group = DashboardProject | DashboardGuardian

GUARDIAN_REPAIR_MARK = "needs repair"
GUARDIAN_REPAIR_DETAIL = "Finish the repair under Status in Legion."


def guardian_repair_ids(data: Dashboard) -> set[str]:
    return {problem.id for problem in data.problems if problem.about == "guardian" and problem.id is not None}


def _group_name(group: Group, repairs: set[str]) -> str:
    return f"{group.name} ({GUARDIAN_REPAIR_MARK})" if isinstance(group, DashboardGuardian) and group.id in repairs else group.name


def _box_columns(boxes: list[Box]) -> BoxGrid:
    return BoxGrid([boxes[::2], boxes[1::2]] if len(boxes) > 1 else [boxes])


def _problems(cells: WorkCells, found: Iterable[DashboardProblem]) -> list[Piece]:
    names = cells.names | {project.id: project.name for project in cells.data.projects}
    pieces: list[Piece] = []
    for problem in found:
        name = names.get(problem.id or "")
        message = f"{name} · {problem.message}" if name else problem.message
        pieces.append(Problem(message, problem.fix) if problem.fix else Lines([Cell(message, role="danger")]))
    return pieces


def _id(group: Group) -> str:
    return f"{'project' if isinstance(group, DashboardProject) else 'guardian'}:{group.id}"


def _work(cells: WorkCells, group: Group) -> list[Work]:
    if isinstance(group, DashboardProject):
        return [item for item in cells.work if cells.in_project(item, group)]
    return [item for item in cells.work if cells.guardian(item) == group.id]


def _mail(letters: list[DashboardLetter] | None, group: Group | None) -> list[DashboardLetter] | None:
    if letters is None or group is None:
        return letters
    if isinstance(group, DashboardProject):
        return [letter for letter in letters if letter.project == group.id]
    return [letter for letter in letters if letter.guardian == group.id]


def _inbox(cells: WorkCells, letters: list[DashboardLetter] | None, label: str, name: str = "", *, project: bool = False) -> Box:
    data = cells.data
    amount = count_text(len(letters)) if letters is not None else "Not known"
    lines: list[str | Cell] = [Cell(f"Inbox · {name}" if name else "Inbox", role="id"), Cell(amount, role="owner" if letters else "muted")]
    rows = []
    projects = {item.id: item.name for item in data.projects}
    for letter in letters or []:
        to = cells.names.get(letter.guardian, letter.guardian) if letter.guardian else projects.get(letter.project or "", "Unassigned")
        where = projects.get(letter.project or "")
        title = f"Letter to {to}" if project and letter.guardian else f"Letter in {where}" if where else "Letter"
        row = [
            Cell(f"{letter.sender or 'Unknown sender'} → {to}", role="guardian"),
            Cell("Written " + activity_text(datetime.fromtimestamp(letter.saved_at, UTC), data.read_at, clock=True), role="muted"),
            Cell(letter.reason, role="owner"),
        ]
        if preview := data.letter_previews.get(letter.id):
            row.append(Cell(preview))
        lines.extend(["", *row])
        rows.append(BoxRow(Cell(title, mark="bullet"), Cell("needs you", role="owner"), id=f"letter:{letter.id}", detail=View([Lines([lines[0], "", *row])])))
    empty = "No letters need you" if letters is not None else "Not known"
    return Box("inbox", Cell(label), rows or [BoxRow(Cell(empty, role="muted"))], Cell(str(len(rows)), role="owner") if rows else Cell(), View([Lines(lines)]))


def _work_box(
    cells: WorkCells, id: str, title: Cell, items: list[Work], *, badge: Cell = Cell(), intro: list[Cell] | None = None, target: str = "", hide_guardian: bool = False, overview: bool = False
) -> Box:
    rows = [cells.row(item, hide_guardian=hide_guardian) for item in items]
    if not cells.data.known or not rows:
        word = "Not known" if not cells.data.known else "No work"
        rows.append(BoxRow(Cell(word, role="muted")))
    detail = None
    if not target:
        lines = [title]
        for row in rows:
            lines.extend([Cell(), row.label])
            if row.value.text:
                lines.append(row.value)
            lines.extend(row.notes)
        detail = View([Lines(lines)])
    if overview:
        for index, item in enumerate(items):
            row = rows[index]
            if isinstance(item, DashboardRun) and item.ended and row.compact_value is not None:
                rows[index] = replace(row, value=row.compact_value)
    return Box(id, title, rows, badge, detail, target, separate=True, intro=intro or [])


def _closing(item: Work) -> bool:
    return isinstance(item, DashboardRun) and item.state not in UNDER_WORK


def _under_work(cells: WorkCells, group: Group, items: list[Work]) -> bool | None:
    if isinstance(group, DashboardProject):
        return group.under_work
    return any(item.state in UNDER_WORK if isinstance(item, DashboardRun) else activity_cell(item.last_activity, cells.data.read_at).role == "recent" for item in items)


def _all(cells: WorkCells, by: str) -> View:
    data = cells.data
    repairs = guardian_repair_ids(data)
    inbox = _inbox(cells, data.letters, "Inbox")
    letters = str(len(data.letters)) if data.letters is not None else "Not known"
    needs = BoxRow(Cell(letters, role="owner" if data.letters else "strong"), notes=[Cell("needs you", role="muted")])
    counters = [Box("needs", Cell(), [needs], detail=inbox.detail, attention=bool(data.letters))]
    categories = {
        "running": [item for item in cells.work if isinstance(item, DashboardRun) and item.state in UNDER_WORK],
        "to close": [item for item in cells.work if _closing(item)],
        "open chats": [item for item in cells.work if not isinstance(item, DashboardRun)],
    }
    for label, items in categories.items():
        box = _work_box(cells, label, Cell(label, role="id"), items)
        counters.append(Box(label, Cell(), [BoxRow(Cell(str(len(items)) if data.known or items else "Not known", role="strong"), notes=[Cell(label, role="muted")])], detail=box.detail))
    groups: Iterable[Group] = data.projects if by == "project" else data.guardians
    boxes = []
    quiet = []
    for group in groups:
        items, letters = _work(cells, group), _mail(data.letters, group)
        if not items and not letters:
            quiet.append(_group_name(group, repairs))
            continue
        project = isinstance(group, DashboardProject)
        intro = [Cell(heading(group), role="muted")] if project and heading(group) else []
        badge = Cell(count(len(letters), "letter"), role="owner") if letters else Cell()
        key = _id(group)
        boxes.append(_work_box(cells, f"card:{key}", Cell(_group_name(group, repairs), role="id" if project else "guardian"), items, badge=badge, intro=intro, target=key, overview=True))
    grid = _box_columns(boxes)
    if by == "project":
        loose = [item for item in cells.work if cells.in_project(item, None)]
        loose_letters = [letter for letter in data.letters or [] if not letter.project or not any(project.id == letter.project for project in data.projects)]
        if loose or loose_letters:
            box = _work_box(cells, "no-project", Cell(NO_PROJECT, role="muted"), loose, badge=Cell(count(len(loose_letters), "letter"), role="owner") if loose_letters else Cell(), overview=True)
            if loose_letters:
                mail = _inbox(cells, loose_letters, "Inbox", NO_PROJECT)
                rows = [*box.rows, *mail.rows] if loose or not data.known else mail.rows
                pieces = [piece for panel in (box.detail if loose else None, mail.detail) if panel for piece in panel.pieces]
                box = Box(box.id, box.title, rows, box.badge, View(pieces), separate=True)
            if not boxes:
                grid = BoxGrid([[box]])
            elif len(grid.columns) == 1:
                grid.columns.append([box])
            else:
                grid.columns[1].append(box)
    other: Iterable[Group] = data.guardians if by == "project" else data.projects
    quiet.extend(_group_name(group, repairs) for group in other if not _work(cells, group) and not _mail(data.letters, group))
    pieces: list[Piece] = [BoxGrid([[box] for box in counters], minimum_width=65), *_problems(cells, data.work_problems)]
    if any(grid.columns):
        pieces.append(grid)
    if not cells.work and data.known:
        pieces.append(Lines(["Nothing is running."]))
    if not data.projects and by == "project" and not any(problem.about == "projects" for problem in data.problems):
        pieces.append(Lines(["No projects yet. A project appears when a Guardian has read its whole context or works on it."]))
    if quiet or not data.known:
        title = "Quiet" if data.known else "Not known"
        pieces.append(Lines([Cell(f"{title}  {' · '.join(quiet)}".rstrip(), role="muted")]))
    return View(pieces)


def _account_box(cells: WorkCells, items: list[Work]) -> Box:
    rows = []
    accounts = {f"{item.tool}:{item.account}": item for item in items}
    for key, account in accounts.items():
        related = [item for item in cells.work if item.account == account.account and item.tool == account.tool]
        own = sum(item.account == account.account and item.tool == account.tool for item in items)
        label = cells.account(account) if account.account else Cell("Not known", role="muted")
        title = Lines([Cell("Account", role="muted"), label, Cell(f"{len(related)} {'piece' if len(related) == 1 else 'pieces'} of work now", role="running")])
        boxes = []
        for project in [*cells.data.projects, None]:
            group = [item for item in related if cells.in_project(item, project)]
            if group:
                boxes.append(_work_box(cells, "", Cell(project.name if project else NO_PROJECT, role="id"), group))
        rows.append(BoxRow(label, Cell(count(own, "item"), role="running"), id=f"account:{key}", detail=View([title, BoxGrid([boxes])])))
    base = _work_box(cells, "accounts", Cell("Accounts at work"), items)
    return Box(base.id, base.title, rows or base.rows, detail=base.detail)


def _focus(cells: WorkCells, group: Group) -> View:
    data = cells.data
    items, letters = _work(cells, group), _mail(data.letters, group)
    project = isinstance(group, DashboardProject)
    status = count_text(len(letters)) if letters else "Inbox · Not known" if letters is None else ""
    title = Cell(group.name, role="id" if project else "guardian")
    heading_rows = [[title, Cell(status, role="owner")]]
    inbox = _inbox(cells, letters, "Inbox" if project else "Needs you", group.name, project=project)
    problems = _problems(cells, (problem for problem in data.work_problems if problem.id in (None, group.id) or problem.about in ("runs", "sessions", "letters")))
    top: list[Piece] = []
    if project:
        left = [_work_box(cells, "now", Cell("Now"), items, badge=Cell(str(len(items)) if items or data.known else "")), inbox]
        details = data.project
        right = []
        if details and details.id == group.id:
            display = project_display(group, details)
            top.append(BoxGrid([[display.goal]]))
            left.append(display.backlog)
            right.append(display.milestone)
        else:
            top.append(BoxGrid([[Box("goal", Cell("Goal"), [BoxRow(Cell(roadmap_status(data, group.id), role="muted"))])]]))
    else:
        if group.id in guardian_repair_ids(data):
            heading_rows.append([Cell(GUARDIAN_REPAIR_DETAIL, role="muted"), Cell()])
        projects = [item for item in data.projects if any(cells.in_project(work, item) for work in items)]
        closing = sum(_closing(item) for item in items)
        summary = f"{len(items) - closing} running or open · {closing} to close · {count(len(projects), 'project')}"
        heading_rows.append([Cell(summary if items or data.known else "Not known", role="muted"), Cell()])
        left = []
        for item in [*projects, None]:
            group_items = [work for work in items if cells.in_project(work, item)]
            if group_items:
                intro = [Cell(heading(item), role="muted")] if item and heading(item) else []
                left.append(_work_box(cells, f"group:{item.id if item else 'none'}", Cell(item.name if item else NO_PROJECT, role="id"), group_items, intro=intro, hide_guardian=True))
        right = [inbox, _account_box(cells, items)]
    return View([ListPiece([], heading_rows, right_state=True), *problems, *top, BoxGrid([left, right] if left and right else [left or right], left_percent=59 if project else 50)])


def dashboard_view(data: Dashboard, *, by: str) -> View:
    cells = WorkCells(data)
    if data.project:
        project = next(item for item in data.projects if item.id == data.project.id)
        return _focus(cells, project)
    return _all(cells, by)


def dashboard_book(data: Dashboard) -> WidgetBook:
    cells = WorkCells(data)
    repairs = guardian_repair_ids(data)
    entries = [PageEntry("all", Cell("All work"), Cell(str(len(cells.work)) if data.known or cells.work else "?", role="muted"))]
    groups: dict[str, Group] = {}
    sections: dict[str, list[Group]] = {"Projects": [*data.projects], "Guardians": [*data.guardians]}
    for label, group_list in sections.items():
        if group_list:
            entries.extend([PageEntry("", Cell()), PageEntry("", Cell(label, role="muted"))])
        for group in group_list:
            items, letters = _work(cells, group), _mail(data.letters, group)
            key = _id(group)
            project = isinstance(group, DashboardProject)
            groups[key] = group
            quiet = not items and not letters and data.known
            amount = str(len(items)) if items or data.known else "?"
            active = _under_work(cells, group, items)
            muted = data.known and not active and not letters and not any(_closing(item) for item in items)
            badge = Cell(amount, role="muted" if amount == "?" else "owner" if letters else "running" if active else "muted") if not quiet else Cell()
            name = Cell(group.name, role="muted" if muted else None)
            compact = None
            if not project and group.id in repairs:
                compact = Cell(parts=[Cell("! ", role="low"), name])
                name = Cell(parts=[name, Cell(" " + GUARDIAN_REPAIR_MARK, role="low")])
            entries.append(PageEntry(key, name, badge, context=group.id if project else "", compact_label=compact))

    def view(selected: str) -> View:
        return _focus(cells, groups[selected]) if selected in groups else _all(cells, "project")

    return WidgetBook(entries, view)
