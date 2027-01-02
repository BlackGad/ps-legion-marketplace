from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from legion.reports._dashboard_needs import total
from legion.reports._dashboard_work import (
    NO_PROJECT,
    Now,
    Work,
    WorkCells,
    heading,
)
from legion.services.dashboard._models import (
    Dashboard,
    DashboardGuardian,
    DashboardLetter,
    DashboardNeed,
    DashboardProject,
)
from legion.services.dispatch._run_state import UNDER_WORK

type Group = DashboardProject | DashboardGuardian

GUARDIAN_REPAIR_MARK = "needs repair"
GUARDIAN_REPAIR_DETAIL = "Finish the repair under Status in Legion."


def guardian_repair_ids(data: Dashboard) -> set[str]:
    return {problem.id for problem in data.problems if problem.about == "guardian" and problem.id is not None}


def _group_name(group: Group, repairs: set[str]) -> str:
    return f"{group.name} ({GUARDIAN_REPAIR_MARK})" if isinstance(group, DashboardGuardian) and group.id in repairs else group.name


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


def _quiet(cells: WorkCells, group: Group) -> bool:
    data = cells.data
    # A window without a story still keeps its Guardian, or its project under work, from being quiet.
    busy = isinstance(group, DashboardProject) and group.under_work
    return not busy and not _work(cells, group) and not total(_of(data.needs, group))


# The projects and Guardians that the browser names as quiet.
def quiet_ids(data: Dashboard) -> set[str]:
    cells = WorkCells(data)
    return {_id(group) for group in [*data.projects, *data.guardians] if _quiet(cells, group)}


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
