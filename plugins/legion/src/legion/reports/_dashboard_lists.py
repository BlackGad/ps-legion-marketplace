from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from legion.console import Cell
from legion.console._list_filter import ListFilter
from legion.reports._dashboard_artifacts import PacksByItem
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
