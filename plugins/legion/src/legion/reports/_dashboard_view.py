from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from legion.console import (
    Cell,
    Lines,
    ListPiece,
    Piece,
    Problem,
    View,
)
from legion.console._box import Box, ListFilter
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.console._page_entry import PageEntry
from legion.console._widget_book import WidgetBook
from legion.reports._dashboard_artifacts import (
    PacksByItem,
    artifact_rows,
    artifacts_view,
    documents_box,
    packs_by_item,
)
from legion.reports._dashboard_goals import goals_badge, goals_box
from legion.reports._dashboard_history import history_box
from legion.reports._dashboard_lists import backlog_box
from legion.reports._dashboard_needs import needs_box, needs_text, total
from legion.reports._dashboard_roadmap import list_badge, printed_backlog, project_display
from legion.reports._dashboard_work import (
    NO_PROJECT,
    Now,
    Work,
    WorkCells,
    age_text,
    heading,
    roadmap_status,
)
from legion.reports._inbox_view import count_text
from legion.reports._limits_view import DashboardLimits, dashboard_limits_view
from legion.reports._name_cells import account_cell, activity_cell
from legion.services.artifacts._file_kinds import READ_FAILED
from legion.services.dashboard._item_detail import work_key
from legion.services.dashboard._models import (
    Dashboard,
    DashboardConversation,
    DashboardGuardian,
    DashboardLetter,
    DashboardNeed,
    DashboardProblem,
    DashboardProject,
    DashboardRun,
    ProjectDetails,
)
from legion.services.dashboard._reader import PROJECT_PAGES
from legion.services.dispatch._run_state import UNDER_WORK
from legion.services.sessions._session import activity_text
from legion.services.strategy._read import roadmap_items

type Group = DashboardProject | DashboardGuardian

GUARDIAN_REPAIR_MARK = "needs repair"
GUARDIAN_REPAIR_DETAIL = "Finish the repair under Status in Legion."


def guardian_repair_ids(data: Dashboard) -> set[str]:
    return {problem.id for problem in data.problems if problem.about == "guardian" and problem.id is not None}


def _group_name(group: Group, repairs: set[str]) -> str:
    return f"{group.name} ({GUARDIAN_REPAIR_MARK})" if isinstance(group, DashboardGuardian) and group.id in repairs else group.name


def _problems(cells: WorkCells, found: Iterable[DashboardProblem]) -> list[Piece]:
    names = cells.names | {project.id: project.name for project in cells.data.projects}
    pieces: list[Piece] = []
    for problem in found:
        name = names.get(problem.id or "")
        message = f"{name} · {problem.message}" if name else problem.message
        pieces.append(Problem(f"! {message}", problem.fix) if problem.fix else Lines([Cell(f"! {message}", role="danger")]))
    return pieces


def _id(group: Group) -> str:
    return f"{'project' if isinstance(group, DashboardProject) else 'guardian'}:{group.id}"


def _work(cells: WorkCells, group: Group) -> list[Work]:
    if isinstance(group, DashboardProject):
        return [item for item in cells.work if cells.in_project(item, group)]
    return [item for item in cells.work if cells.guardian(item) == group.id]


# The requests or letters that belong to one page.
def _of[T: (DashboardNeed, DashboardLetter)](items: list[T], group: Group | None) -> list[T]:
    if group is None:
        return items
    if isinstance(group, DashboardProject):
        return [item for item in items if item.project == group.id]
    return [item for item in items if item.guardian == group.id]


def _inbox(cells: WorkCells, group: Group | None = None) -> Box:
    data = cells.data
    letters = _of(data.letters, group) if data.letters is not None else None
    amount = count_text(len(letters)) if letters is not None else "Not known"
    lines: list[str | Cell] = [Cell(f"Inbox · {group.name}" if group else "Inbox", role="id"), Cell(amount, role="owner" if letters else "muted")]
    rows = []
    projects = {item.id: item.name for item in data.projects}
    for letter in letters or []:
        to = cells.names.get(letter.guardian, letter.guardian) if letter.guardian else projects.get(letter.project or "", "Unassigned")
        where = projects.get(letter.project or "")
        title = f"Letter in {where}" if where else "Letter"
        if isinstance(group, DashboardProject) and letter.guardian:
            title = f"Letter to {to}"
        row = [
            Cell(f"{letter.sender or 'Unknown sender'} → {to}", role="guardian"),
            Cell("Written " + activity_text(datetime.fromtimestamp(letter.saved_at, UTC), data.read_at, clock=True), role="muted"),
            Cell(letter.reason, role="owner"),
        ]
        if preview := data.letter_previews.get(letter.id):
            row.append(Cell(preview))
        lines.extend(["", *row])
        detail = View([Lines([lines[0], "", *row])])
        if isinstance(group, DashboardGuardian):
            title = f"Letter from {letter.sender or 'Unknown sender'}"
            age = age_text(datetime.fromtimestamp(letter.saved_at, UTC), data.read_at)
            value = Cell(parts=[Cell(age, role="muted"), Cell("  ›", role="owner")])
            rows.append(BoxRow(Cell(title, role="strong"), value, [Cell(f"Inbox · {letter.reason}", role="muted")], f"letter:{letter.id}", detail))
        else:
            rows.append(BoxRow(Cell(title, mark="bullet"), Cell("needs you", role="owner"), id=f"letter:{letter.id}", detail=detail))
    empty = "No letters need you" if letters is not None else "Not known"
    return Box("inbox", Cell("Inbox"), rows or [BoxRow(Cell(empty, role="muted"))], Cell(str(len(rows)), role="owner") if rows else Cell(), View([Lines(lines)]))


def _quiet(cells: WorkCells, group: Group) -> bool:
    data = cells.data
    # A window without a story still keeps its Guardian, or its project under work, from being quiet.
    busy = isinstance(group, DashboardProject) and group.under_work
    return not busy and not _work(cells, group) and not total(_of(data.needs, group))


# The projects and Guardians that both the terminal and the browser name as quiet.
def quiet_ids(data: Dashboard) -> set[str]:
    cells = WorkCells(data)
    return {_id(group) for group in [*data.projects, *data.guardians] if _quiet(cells, group)}


def _work_box(
    cells: WorkCells,
    id: str,
    title: Cell,
    items: Sequence[Work],
    *,
    badge: Cell = Cell(),
    intro: list[Cell] | None = None,
    now: Now | None = None,
) -> Box:
    rows = cells.now_rows(now) if now is not None else [cells.row(item) for item in items]
    if not cells.data.known or not rows:
        word = "Not known" if not cells.data.known else "No work"
        rows.append(BoxRow(Cell(word, role="muted")))
    lines = [title]
    for row in rows:
        lines.extend([Cell(), row.label])
        if row.value.text:
            lines.append(row.value)
        lines.extend(row.notes)
    return Box(id, title, rows, badge, View([Lines(lines)]), separate=True, intro=intro or [])


def _closing(item: Work) -> bool:
    return isinstance(item, DashboardRun) and item.state not in UNDER_WORK


def _under_work(cells: WorkCells, group: Group, items: list[Work]) -> bool | None:
    if isinstance(group, DashboardProject):
        return group.under_work
    return any(item.state in UNDER_WORK if isinstance(item, DashboardRun) else activity_cell(item.last_activity, cells.data.read_at).role == "recent" for item in items)


@dataclass(frozen=True)
class NowGroup:
    id: str
    name: str
    roadmap: str
    now: Now


@dataclass(frozen=True)
class AccountWork:
    tool: str
    name: str
    color: str | None
    count: int = 0


@dataclass(frozen=True)
class GuardianWork:
    guardian: str
    own: list[AccountWork]
    workers: list[AccountWork]


def _now_groups(cells: WorkCells, *, by: str) -> list[NowGroup]:
    data = cells.data
    repairs = guardian_repair_ids(data)
    groups: Iterable[Group] = data.guardians if by == "guardian" else data.projects
    found = []
    for group in groups:
        items = _work(cells, group)
        if items or total(_of(data.needs, group)):
            roadmap = heading(group) if isinstance(group, DashboardProject) else ""
            found.append(NowGroup(_id(group), _group_name(group, repairs), roadmap, Now.from_items(items)))
    if by == "project":
        loose = [item for item in cells.work if cells.in_project(item, None)]
        if loose:
            found.append(NowGroup("", NO_PROJECT, "", Now.from_items(loose)))
    return found


def _account_groups(cells: WorkCells) -> list[GuardianWork]:
    runs: dict[str, Counter[tuple[str, str]]] = {}
    for run in cells.data.runs or []:
        if run.state in UNDER_WORK and run.account:
            runs.setdefault(run.guardian, Counter())[run.tool, run.account] += 1

    def account(tool: str, name: str, count: int = 0) -> AccountWork:
        descriptor = cells.tools.get(tool)
        return AccountWork(tool, name, descriptor.account_color if descriptor else None, count)

    groups = []
    guardians = {guardian.id: guardian.conversations for guardian in cells.data.guardians}
    for guardian in dict.fromkeys([*guardians, *runs]):
        own = sorted({(chat.tool, chat.account) for chat in guardians.get(guardian, []) if chat.window and chat.account})
        workers = sorted(runs.get(guardian, {}).items())
        if own or workers:
            groups.append(GuardianWork(guardian, [account(*item) for item in own], [account(*item, amount) for item, amount in workers]))
    return groups


def browser_overview(cells: WorkCells) -> dict[str, object]:
    return {
        **{by: [{"id": group.id, "name": group.name, "roadmap": group.roadmap, "now": group.now.browser()} for group in _now_groups(cells, by=by)] for by in ("project", "guardian")},
        "accounts": _account_groups(cells),
        "now": Now.from_items(cells.work).browser(),
    }


def _all_now(cells: WorkCells, by: str, now: Now) -> list[Box]:
    boxes = []
    for group in _now_groups(cells, by=by):
        role = "guardian" if by == "guardian" else "id"
        label = Cell(group.name, role=role)
        intro = [Cell(group.roadmap, role="muted")] if group.roadmap else []
        rows = cells.now_rows(group.now, compact=now.compact)
        badge = Cell(f"{group.now.running} running") if group.now.running else Cell()
        boxes.append(Box(f"card:{group.id or 'no-project'}", label, rows, badge, target=group.id, intro=intro, separate=True))
    if not boxes or not cells.data.known:
        row = BoxRow(Cell("Nothing is running." if cells.data.known else "Not known", role="muted"))
        boxes.append(Box("now-empty", Cell(), [row], framed=False))
    return boxes


def _runs_on(cells: WorkCells, accounts: list[AccountWork]) -> Cell:
    parts = [Cell("runs on ", role="muted")]
    for item in accounts:
        if len(parts) > 1:
            parts.append(Cell(" · "))
        parts.append(account_cell(item.name, item.tool, cells.tools.get(item.tool)))
    return Cell(parts=parts)


def _all_accounts(cells: WorkCells, quiet: list[str], *, guardian: str = "") -> Box:
    rows = []
    repairs = guardian_repair_ids(cells.data)
    for group in _account_groups(cells):
        if guardian and group.guardian != guardian:
            continue
        if not guardian:
            name = cells.names.get(group.guardian, group.guardian)
            if group.guardian in repairs:
                name += f" ({GUARDIAN_REPAIR_MARK})"
            rows.append(BoxRow(Cell(name, role="guardian"), notes=[_runs_on(cells, group.own)] if group.own else [], above="line" if rows else None))
        else:
            for account in group.own:
                label = account_cell(account.name, account.tool, cells.tools.get(account.tool))
                rows.append(BoxRow(label, Cell("overseer", role="guardian")))
        for account in group.workers:
            label = account_cell(account.name, account.tool, cells.tools.get(account.tool))
            members = [run for run in cells.data.runs or [] if run.guardian == group.guardian and run.tool == account.tool and run.account == account.name and run.state in UNDER_WORK]
            detail = _work_box(cells, "", label, members).detail
            above = "line" if guardian and group.own and account is group.workers[0] else "nothing"
            rows.append(BoxRow(label, Cell(str(account.count), role="running"), id=f"account:{group.guardian}:{account.tool}:{account.name}", detail=detail, above=above))
    if not rows or not cells.data.known:
        rows.append(BoxRow(Cell("No work" if cells.data.known else "Not known", role="muted")))
    if quiet:
        rows.append(BoxRow(Cell(f"Quiet  {' · '.join(quiet)}", role="muted"), above="line"))
    return Box("accounts", Cell("Accounts at work"), rows)


def needs_pieces(box: Box) -> list[Piece]:
    if box.framed or box.footer:
        return [BoxGrid([[box]])]
    return [Lines([box.rows[0].label])] if box.rows else []


def _all(cells: WorkCells, by: str, *, printed: bool = False, limits: DashboardLimits | None = None) -> View:
    data = cells.data
    needed = needs_box(cells, data.needs, has_letters=bool(data.letters), printed=printed)
    pieces = [*needs_pieces(needed), *_problems(cells, data.work_problems)]
    if data.letters or data.letters is None:
        pieces.append(BoxGrid([[_inbox(cells)]]))
    if limits is not None:
        pieces.extend(dashboard_limits_view(limits, data.read_at))
    names = []
    if data.known:
        quiet = quiet_ids(data)
        repairs = guardian_repair_ids(data)
        ordered = [*data.guardians, *data.projects] if by == "guardian" else [*data.projects, *data.guardians]
        names = [_group_name(group, repairs) for group in ordered if _id(group) in quiet]
    now = Now.from_items(cells.work)
    pieces.append(Lines([Cell(f"Now  {now.running} running" if now.running else "Now", role="muted")]))
    pieces.append(BoxGrid([_all_now(cells, by, now), [_all_accounts(cells, [] if printed else names)]], left_percent=62))
    if printed and names:
        pieces.append(Lines([Cell(f"Quiet  {' · '.join(names)}", role="muted")]))
    if not data.projects and by == "project" and not any(problem.about == "projects" for problem in data.problems):
        pieces.append(Lines(["No projects yet. A project appears when a Guardian has read its whole context or works on it."]))
    return View(pieces)


def _focus(cells: WorkCells, group: Group, packs: PacksByItem, *, printed: bool = False) -> View:
    data = cells.data
    items = _work(cells, group)
    needs = _of(data.needs, group)
    project = isinstance(group, DashboardProject)
    waiting = total(needs)
    status = needs_text(waiting) if waiting else ""
    title = Cell(group.name, role="id" if project else "guardian")
    heading_rows = [[title, Cell(status if project else "", role="owner")]]
    has_letters = bool(_of(data.letters, group)) if data.letters is not None else None
    needed = needs_box(cells, needs, has_letters=has_letters, show_project=not project, show_guardian=project, printed=printed)
    problems = _problems(cells, (problem for problem in data.work_problems if problem.id in (None, group.id) or problem.about in ("runs", "sessions", "letters")))
    inbox = _inbox(cells, group)
    before: list[Piece] = []
    after: list[Piece] = []
    if project:
        now = Now.from_items(items)
        before.extend(needs_pieces(needed))
        badge = Cell(f"{now.running} running") if now.running else Cell()
        left = [_work_box(cells, "now", Cell("Now"), items, badge=badge, now=now)]
        if inbox.badge.text or data.letters is None:
            left.append(inbox)
        details = data.project
        if details and details.id == group.id:
            display = project_display(details, packs, terminal=not printed, printed=printed)
            if printed:
                left.append(printed_backlog(details))
            right = [display.milestone]
            after.append(BoxGrid([display.top]))
        else:
            status = Cell(roadmap_status(data, group.id), role="muted")
            right = [Box("milestone", Cell("Current milestone"), [BoxRow(status)])]
            after.append(BoxGrid([[Box("goal", Cell("Goal"), [BoxRow(status)])]]))
    else:
        if group.id in guardian_repair_ids(data):
            heading_rows.append([Cell(GUARDIAN_REPAIR_DETAIL, role="muted"), Cell()])
        if inbox.badge.text:
            rows = [*needed.rows, *inbox.rows]
            needed = replace(needed, title=Cell("Needs you", role="owner"), rows=rows, badge=Cell(str(len(rows)), role="owner"), detail=None, framed=True, attention=True)
        before.extend(needs_pieces(needed))
        if data.letters is None:
            before.append(BoxGrid([[inbox]]))
        before.extend(problems)
        problems = []
        now = Now.from_items(items)
        if now.windows:
            before.append(Lines([Cell(f"Windows  {len(now.windows)}", role="muted")]))
            rows = cells.now_rows(Now(now.windows, []), guardian_page=True)
            before.append(BoxGrid([[Box("window:" + row.id, Cell(), [row]) for row in rows]]))
        else:
            before.append(Lines([Cell("No open window." if data.known else "Open windows not known.", role="muted")]))
        before.append(Lines([Cell(f"Now  {now.running} running" if now.running else "Now", role="muted")]))
        left = []
        for item in [*data.projects, None]:
            runs = [run for run in now.runs if cells.in_project(run, item)]
            if runs:
                intro = [Cell(heading(item), role="muted")] if item and heading(item) else []
                rows = cells.now_rows(Now([], runs), compact=now.compact, guardian_page=True)
                left.append(Box(f"group:{item.id if item else 'none'}", Cell(item.name if item else NO_PROJECT, role="id"), rows, intro=intro, separate=True))
        if not left:
            left.append(_work_box(cells, "now-empty", Cell(), []))
        right = [_all_accounts(cells, [], guardian=group.id)]
    return View([ListPiece([], heading_rows, right_state=True), *before, *problems, BoxGrid([left, right] if left and right else [left or right], left_percent=59), *after])


def dashboard_view(data: Dashboard, *, by: str) -> View:
    cells = WorkCells(data, story_below=True)
    project = next((item for item in data.projects if data.project and item.id == data.project.id), None)
    view = _focus(cells, project, {}, printed=True) if project else _all(cells, by, printed=True)
    # Print has no details to open, so each window's story and reasons follow, once.
    pieces = list(view.pieces)
    for chat in _work(cells, project) if project else cells.work:
        if isinstance(chat, DashboardConversation) and (chat.story or any(cells.waits(chat))):
            guardian = Cell(cells.names.get(cells.guardian(chat), cells.guardian(chat)), role="guardian")
            name = Cell(parts=[Cell(chat.title or "Untitled conversation", role="strong"), Cell(" · "), guardian])
            pieces.append(Lines([name, *cells.told(chat)]))
    return View(pieces)


def _page(cells: WorkCells, project: DashboardProject, page: str, details: ProjectDetails, packs: PacksByItem, artifact_links: dict[str, dict[str, str]]) -> View:
    failed = False
    if page == "history":
        body = BoxGrid([[history_box(details, artifact_links, cells.data.read_at.astimezone().date())]])
        if details.history is not None:
            opened = details.history.opened
            failed = bool(opened.problem and not opened.missing) if opened else bool(details.history.problems)
    elif page == "backlog":
        body = BoxGrid([[backlog_box(details, packs, cells.data.read_at.astimezone().date())]])
    elif page == "documents":
        body = BoxGrid([[documents_box(cells.data)]])
        failed = bool(cells.data.artifact_file and cells.data.artifact_file[2] == READ_FAILED)
    else:
        body = BoxGrid([[goals_box(details, packs, cells.data.read_at.astimezone().date())]])
    problems = _problems(cells, (problem for problem in cells.data.work_problems if problem.id == project.id))
    if page == "goals":
        problems.extend(Lines([Cell(problem, role="muted")]) for problem in details.roadmap.problems)
    return View([Lines([Cell(f"{project.name} › {page.title()}", role="id")]), *problems, body], read_failed=failed)


def dashboard_book(data: Dashboard, *, limits: DashboardLimits | None = None) -> WidgetBook:
    cells = WorkCells(data)
    repairs = guardian_repair_ids(data)
    artifacts = artifact_rows(data)
    packs = packs_by_item(artifacts)
    artifact_badge = Cell(artifacts.count, role="muted")

    def badge_for(items: list[Work], waiting: int) -> Cell:
        running = sum(isinstance(item, DashboardRun) and item.state in UNDER_WORK for item in items)
        badge = Cell("?", role="muted") if not data.known else Cell(str(running) if running else "", role="running")
        if not waiting:
            return badge
        return Cell(parts=[badge, Cell(" " if badge.text else ""), Cell(f"◆ {waiting}", role="owner")])

    entries = [PageEntry("all", Cell("All work"), badge_for(cells.work, total(data.needs)))]
    groups: dict[str, Group] = {}
    pages: dict[str, tuple[DashboardProject, str]] = {}
    details = data.project
    artifact_group = f"project:{details.id}" if details else data.artifact_owner
    sections: dict[str, list[Group]] = {"Projects": [*data.projects], "Guardians": [*data.guardians]}
    for label, group_list in sections.items():
        if group_list:
            entries.extend([PageEntry("", Cell()), PageEntry("", Cell(label, role="muted"))])
        for group in group_list:
            items = _work(cells, group)
            waiting = total(_of(data.needs, group))
            key = _id(group)
            project = isinstance(group, DashboardProject)
            groups[key] = group
            active = _under_work(cells, group, items)
            muted = data.known and not active and not waiting and not any(_closing(item) for item in items)
            badge = badge_for(items, waiting)
            name = Cell(group.name, role="muted" if muted else None)
            compact = None
            if not project and group.id in repairs:
                compact = Cell(parts=[Cell("! ", role="low"), name])
                name = Cell(parts=[name, Cell(" " + GUARDIAN_REPAIR_MARK, role="low")])
            entries.append(PageEntry(key, name, badge, context=group.id if project else key, compact_label=compact))
            if isinstance(group, DashboardProject):
                badges = (
                    (
                        goals_badge(details),
                        list_badge(details.backlog, details.backlog_problems),
                        Cell(),
                        artifact_badge,
                        list_badge(len(details.history.items), details.history.problems) if details.history else Cell(),
                    )
                    if details and details.id == group.id
                    else (Cell(),) * len(PROJECT_PAGES)
                )
                for page, badge in zip(PROJECT_PAGES, badges, strict=True):
                    address = f"{group.id}/{page}"
                    identity = f"project:{address}"
                    pages[identity] = group, page
                    entries.append(PageEntry(identity, Cell(f"  {page.title()}"), badge, context=address, parent=key))
            elif not project and key == artifact_group:
                address = f"{key}/artifacts"
                entries.append(PageEntry(address, Cell("  Artifacts"), artifact_badge, context=address, parent=key))

    def view(selected: str) -> View:
        if selected == f"{artifact_group}/artifacts" and (group := groups.get(artifact_group)):
            failed = any(not problem.get("id") for problem in artifacts.problems) or bool(data.artifact_file and data.artifact_file[2] == READ_FAILED)
            failed_openers = frozenset(f"{data.artifact_owner}/artifacts/{identifier}" for problem in artifacts.problems if (identifier := problem.get("id")))
            return View([Lines([Cell(f"{group.name} › Artifacts", role="id")]), *artifacts_view(data, artifacts)], read_failed=failed, failed_openers=failed_openers)
        if selected in pages:
            project, page = pages[selected]
            if details and details.id == project.id:
                return _page(cells, project, page, details, packs, artifacts.links)
            default = "week" if page == "history" else "all"
            loading = Box(page, Cell(page.title()), [BoxRow(Cell("Loading…", role="muted"))], filters=[ListFilter(default, default.title())], default_filter=default)
            return View([BoxGrid([[loading]])])
        return _focus(cells, groups[selected], packs) if selected in groups else _all(cells, "project", limits=limits)

    titles = {work_key(item): item.title for item in roadmap_items(details.roadmap)} if details else {}
    return WidgetBook(entries, view, closed_work=details.closed_work if details else {}, work_titles=titles)
