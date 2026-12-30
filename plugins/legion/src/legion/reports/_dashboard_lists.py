import re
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

_REASON_LINE_LIMIT = 96


@dataclass
class ListRow:
    id: str
    place: str
    mark: str
    title: str
    subtitle: str
    value: str
    tags: tuple[str, ...]


@dataclass
class ListPage:
    rows: list[ListRow]
    filters: list[ListFilter]
    badge: Cell
    read_failed: bool


@dataclass
class BacklogPreview:
    id: str
    title: str
    day: str
    sections: list[tuple[str, str]]
    error: str


def parked_day(identifier: str) -> date:
    return datetime.strptime(identifier[:15], "%Y%m%d-%H%M%S").replace(tzinfo=UTC).astimezone().date()


def _write_day(day: date, today: date) -> str:
    if day == today:
        return "today"
    year = f" {day.year}" if day.year != today.year else ""
    return f"{day.day} {day:%B}{year}"


def _reason_line(reason: str) -> str:
    lines = reason.strip().splitlines()
    if not lines:
        return ""
    line = " ".join(lines[0].split())
    sentence = re.split(r"(?<=[.!?])\s+", line, maxsplit=1)[0]
    if len(sentence) <= _REASON_LINE_LIMIT and sentence == line and len(lines) == 1:
        return sentence
    return sentence[: _REASON_LINE_LIMIT - 1].rstrip().removesuffix(".").removesuffix("…") + "…"


def backlog_page(details: ProjectDetails, today: date) -> ListPage:
    rows = []
    for item in details.backlog_items:
        day = parked_day(item.id)
        age = (today - day).days
        tags = ("all", "new") if 0 <= age < 7 else ("all", "older") if age >= 7 else ("all",)
        rows.append(ListRow(f"backlog:{item.id}", f"{details.id}/backlog/{item.id}", "backlog", item.title, _reason_line(item.reason), _write_day(day, today), tags))
    filters = [ListFilter(key, label, len({row.id for row in rows if key in row.tags})) for key, label in (("all", "All"), ("new", "New this week"), ("older", "Older"))]
    return ListPage(rows, filters, list_badge(details.backlog, details.backlog_problems), incomplete_items(details.backlog_problems))


def backlog_preview(details: ProjectDetails, today: date) -> BacklogPreview | None:
    if (item := details.opened_backlog) is None:
        return None
    words = details.opened_words
    sections = [
        ("Why it matters", item.reason),
        (words.get("label", "Notes"), words.get("text", "")),
        ("Notes", words.get("notes", "")),
        ("Where it comes from", item.origin),
    ]
    return BacklogPreview(f"backlog:{item.id}", item.title, _write_day(parked_day(item.id), today), [(label, text) for label, text in sections if text], words.get("error", ""))


def backlog_box(details: ProjectDetails, packs: PacksByItem, today: date) -> Box:
    page = backlog_page(details, today)
    opened = backlog_preview(details, today)
    loading = View([Lines(["Loading…"])])
    preview = loading
    if opened:
        lines = [Cell(f"Parked {opened.day}", role="muted")]
        for label, text in opened.sections:
            shown = f"“{text}”" if label == "Your words" else text
            lines.extend([Cell(), Cell(label, role="strong"), *(Cell(line) for line in shown.splitlines())])
        if opened.error:
            lines.extend([Cell(), Cell(opened.error, role="muted")])
        frame = Box("preview", Cell(opened.title), [], Cell("Esc"), intro=lines, repeat_cut_title=True)
        preview = View([BoxGrid([[frame]]), *pack_links(packs.get(opened.id.removeprefix("backlog:"), []))])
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
            detail=preview if opened and row.id == opened.id else loading,
        )
        for row in page.rows
    ]
    empty = Cell("Not known" if details.backlog_problems else "No open items", role="muted")
    return Box("backlog", Cell("Backlog"), rows or [BoxRow(empty)], page.badge, filters=page.filters, read_failed=page.read_failed)
