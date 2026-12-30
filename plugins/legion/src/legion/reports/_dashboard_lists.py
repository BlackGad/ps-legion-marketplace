from dataclasses import dataclass
from datetime import UTC, date, datetime

from legion.console import Cell, Lines, View
from legion.console._box import Box, ListFilter
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.reports._dashboard_artifacts import PacksByItem, pack_links
from legion.reports._dashboard_roadmap import list_badge
from legion.services.dashboard._models import ProjectDetails
from legion.services.strategy._read import incomplete_items


@dataclass
class ListRow:
    id: str
    place: str
    mark: str
    title: str
    subtitle: str
    value: str
    tags: tuple[str, ...]
    tally: str = ""
    group: str = ""


@dataclass
class ListPage:
    rows: list[ListRow]
    filters: list[ListFilter]
    badge: Cell
    read_failed: bool


def list_filters(rows: list[ListRow], labels: dict[str, str]) -> list[ListFilter]:
    return [ListFilter(key, label, len({row.id for row in rows if key in row.tags})) for key, label in labels.items()]


def parked_day(identifier: str) -> date:
    return datetime.strptime(identifier[:15], "%Y%m%d-%H%M%S").replace(tzinfo=UTC).astimezone().date()


def backlog_page(details: ProjectDetails, today: date) -> ListPage:
    rows = []
    for item in details.backlog_items:
        day = parked_day(item.id)
        age = (today - day).days
        tags = ("all", "new") if 0 <= age < 7 else ("all", "older") if age >= 7 else ("all",)
        value = "today" if age == 0 else f"{day.day} {day:%B}"
        rows.append(ListRow(f"backlog:{item.id}", f"{details.id}/backlog/{item.id}", "backlog", item.title, item.status.capitalize(), value, tags))
    filters = list_filters(rows, {"all": "All", "new": "New this week", "older": "Older"})
    return ListPage(rows, filters, list_badge(details.backlog, details.backlog_problems), incomplete_items(details.backlog_problems))


def backlog_box(details: ProjectDetails, packs: PacksByItem, today: date) -> Box:
    page = backlog_page(details, today)
    opened = details.opened_backlog
    preview = View([Lines(["Loading…"])])
    if opened:
        day = parked_day(opened.id)
        parked = "today" if day == today else f"{day.day} {day:%B %Y}"
        lines = [Cell(f"Parked {parked}", role="muted"), Cell(), Cell("Why it matters", role="strong"), Cell(opened.reason)]
        words = details.opened_words
        for label, text in ((words.get("label", "Notes"), words.get("text")), ("Notes", words.get("notes") or words.get("error")), ("Where it comes from", opened.origin)):
            if text:
                lines.extend([Cell(), Cell(label, role="strong"), Cell(text)])
        frame = Box("preview", Cell(opened.title), [], Cell("Esc"), intro=lines)
        preview = View([BoxGrid([[frame]]), *pack_links(packs.get(opened.id, []))])
    rows = [
        BoxRow(
            Cell(row.title),
            Cell(row.value, role="muted"),
            [Cell("  " + row.subtitle, role="muted")],
            id=row.id,
            context=row.place,
            mark=Cell("▤ ", role="backlog"),
            tags=row.tags,
            fit_notes=True,
            detail=preview if opened is None or row.id == f"backlog:{opened.id}" else View([Lines(["Loading…"])]),
        )
        for row in page.rows
    ]
    empty = Cell("Not known" if details.backlog_problems else "No open items", role="muted")
    return Box("backlog", Cell("Backlog"), rows or [BoxRow(empty)], page.badge, filters=page.filters, read_failed=page.read_failed)
