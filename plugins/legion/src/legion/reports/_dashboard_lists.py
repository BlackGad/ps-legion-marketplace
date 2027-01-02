from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from legion.console import Cell, Lines, View
from legion.console._box import Box, ListFilter
from legion.console._box_row import BoxRow
from legion.reports._dashboard_artifacts import PacksByItem, pack_links
from legion.reports._dashboard_roadmap import list_badge, newest_backlog
from legion.reports._dashboard_work import count
from legion.services.dashboard._models import ProjectDetails
from legion.services.strategy._read import incomplete_items

_REASON_LINE_LIMIT = 160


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
class BacklogRow(ListRow):
    artifacts: str = ""


@dataclass
class ListPage:
    rows: list[ListRow]
    filters: list[ListFilter]
    badge: Cell
    read_failed: bool
    empty: str = ""


@dataclass
class BacklogPreview:
    id: str
    title: str
    day: str
    sections: list[tuple[str, str]]
    error: str


def list_filters(rows: Sequence[ListRow], labels: dict[str, str], *, without_count: str = "") -> list[ListFilter]:
    return [ListFilter(key, label, None if key == without_count else len({row.id for row in rows if key in row.tags})) for key, label in labels.items()]


def list_empty(text: str, failed: bool) -> str:
    return "Not known" if failed else text


def list_preview(title: str, lines: list[Cell], packs: list[dict[str, str]], *, repeat_cut_title: bool = False) -> View:
    links = pack_links(packs)
    return View([Lines(lines), *links], frame_title=title, frame_tail=len(links), repeat_cut_title=repeat_cut_title)


def parked_day(identifier: str) -> date:
    return datetime.strptime(identifier[:15], "%Y%m%d-%H%M%S").replace(tzinfo=UTC).astimezone().date()


def write_day(day: date, today: date, *, relative: bool = True, with_year: bool = False) -> str:
    if relative and day == today:
        return "today"
    year = f" {day.year}" if with_year or day.year != today.year else ""
    return f"{day.day} {day:%B}{year}"


def _reason_line(reason: str) -> str:
    line = " ".join(reason.strip().partition("\n")[0].split())
    return line if len(line) <= _REASON_LINE_LIMIT else line[: _REASON_LINE_LIMIT - 1].rstrip() + "…"


def backlog_page(details: ProjectDetails, today: date, *, packs: PacksByItem | None = None) -> ListPage:
    rows = []
    for item in newest_backlog(details):
        day = parked_day(item.id)
        age = (today - day).days
        tags = ("all", "new") if 0 <= age < 7 else ("all", "older") if age >= 7 else ("all",)
        artifacts = len(packs.get(item.id, [])) if packs is not None else 0
        rows.append(
            BacklogRow(
                f"backlog:{item.id}",
                f"{details.id}/backlog/{item.id}",
                "backlog",
                item.title,
                _reason_line(item.reason),
                write_day(day, today),
                tags,
                artifacts=count(artifacts, "artifact") if artifacts else "",
            )
        )
    filters = list_filters(rows, {"all": "All", "new": "New this week", "older": "Older"})
    return ListPage(rows, filters, list_badge(details.backlog, details.backlog_problems), incomplete_items(details.backlog_problems), "No open items")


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
    return BacklogPreview(f"backlog:{item.id}", item.title, write_day(parked_day(item.id), today), [(label, text) for label, text in sections if text], words.get("error", ""))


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
        preview = list_preview(opened.title, lines, packs.get(opened.id.removeprefix("backlog:"), []), repeat_cut_title=True)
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
    empty = Cell(list_empty(page.empty, bool(details.backlog_problems)), role="muted")
    return Box("backlog", Cell("Backlog"), rows or [BoxRow(empty)], page.badge, filters=page.filters, read_failed=page.read_failed)
