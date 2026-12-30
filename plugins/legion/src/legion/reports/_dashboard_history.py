import json
from calendar import day_name, month_name
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from itertools import groupby
from operator import itemgetter
from typing import Literal

from legion.console import Cell
from legion.console._box import Box, ListFilter
from legion.console._box_row import BoxRow
from legion.console._cell import CellRole
from legion.core._strategy_models import ClosedItem
from legion.reports._dashboard_artifacts import PacksByItem
from legion.reports._dashboard_lists import (
    ListRow,
    list_empty,
    list_filters,
    list_preview,
    write_day,
)
from legion.reports._dashboard_roadmap import list_badge
from legion.services.dashboard._models import ProjectDetails
from legion.services.strategy import _history

HISTORY_EMPTY = "No closed items."


@dataclass(frozen=True)
class MarkdownText:
    text: str
    role: CellRole | None = None


@dataclass(frozen=True)
class HistoryRow:
    id: str
    item: str
    kind: Literal["goal", "milestone", "task", "backlog"]
    title: str
    outcome: str
    when: str
    time: str
    inside: str
    why: str
    address: str
    legacy: bool
    packs: list[dict[str, str]]


@dataclass(frozen=True)
class HistoryDay:
    id: str
    label: str
    date: str
    tags: tuple[str, ...]
    rows: list[HistoryRow]


# The day and time on the owner's clock. A row of an old table has its saved day only.
def _placed(item: ClosedItem) -> tuple[str, float, ClosedItem]:
    if item.finished is None:
        return item.date, float("-inf"), item
    local = item.finished.astimezone()
    return local.date().isoformat(), local.timestamp(), item


def history_filters(days: list[HistoryDay]) -> list[ListFilter]:
    rows = [ListRow(row.id, row.address, row.kind, row.title, row.why or row.inside, row.outcome, day.tags) for day in days for row in day.rows]
    return list_filters(rows, {"today": "Today", "yesterday": "Yesterday", "week": "Week", "all": "All", "custom": "Custom range"}, without_count="custom")


def history_days(details: ProjectDetails, packs: PacksByItem, today: date) -> list[HistoryDay]:
    days: list[HistoryDay] = []
    if details.history is None:
        return days
    seen: Counter[str] = Counter()
    newest = sorted(map(_placed, details.history.items), key=itemgetter(0, 1), reverse=True)
    for day, placed in groupby(newest, key=itemgetter(0)):
        when = date.fromisoformat(day)
        age = (today - when).days
        label = "Today" if age == 0 else "Yesterday" if age == 1 else day_name[when.weekday()]
        tags = ("all",) + (("week",) if 0 <= age < 7 else ()) + (("today",) if age == 0 else ("yesterday",) if age == 1 else ())
        rows = []
        for _, _, item in placed:
            identity = json.dumps([item.kind, item.id, item.date, item.file, item.title, item.closed, item.parent, item.why if not item.closed else ""])
            seen[identity] += 1
            rows.append(
                HistoryRow(
                    id=f"{identity}:{seen[identity]}",
                    item=item.id,
                    kind=item.kind,
                    title=item.title,
                    outcome=_outcome(item.outcome),
                    when=write_day(when, today, relative=False, with_year=True),
                    time=item.finished.astimezone().strftime("%H:%M") if item.finished else "",
                    inside=item.inside,
                    why=item.why if item.why != _history.NOT_RECORDED else "",
                    address=f"{details.id}/history/{item.file.removeprefix('history/')}" if item.file else "",
                    legacy=item.closed is None,
                    packs=packs.get(item.id, []),
                )
            )
        days.append(HistoryDay(day, label, write_day(when, today, relative=False), tags, rows))
    return days


def _outcome(value: str) -> str:
    return "removed" if value in ("dropped", "removed") else value or "done"


_FACT_LABELS = {
    "result": "What came out",
    "reason": "Why it was removed",
    "description": "Description",
    "finished": "Finished",
    "waitingOn": "Waiting on",
    "origin": "Origin",
    "parkedBecause": "Why it was parked",
}
_PRESENTED_FACTS = {*_FACT_LABELS, "id", "kind", "title", "outcome", "closed", "tracker", "fromBacklog"}


def _fact_lines(facts: dict[str, object]) -> list[Cell | MarkdownText]:
    shown: list[Cell | MarkdownText] = []
    removed = facts.get("outcome") in ("dropped", "removed")
    for key, default_label in _FACT_LABELS.items():
        value = facts.get(key)
        if not isinstance(value, str) or value == _history.NOT_RECORDED:
            continue
        label = default_label
        if removed and key == "result":
            if facts.get("reason") not in (None, "", _history.NOT_RECORDED):
                continue
            label = _FACT_LABELS["reason"]
        if key == "finished":
            if value == facts.get("closed"):
                continue
            try:
                at = datetime.fromisoformat(value)
            except ValueError:
                continue
            else:
                value = f"{at.day} {month_name[at.month]} {at.year} at {at:%H:%M:%S} UTC"
        shown.append(Cell(label, role="strong"))
        if key == "parkedBecause":
            shown.append(MarkdownText(value))
        else:
            shown.extend(Cell(line) for line in value.split("\n"))
    tracker = facts.get("tracker")
    if isinstance(tracker, dict):
        provider = tracker.get("provider", "")
        provider = "GitHub" if provider == "github" else provider
        shown.append(Cell(f"{provider} {tracker.get('id', '')}".strip()))
        if url := tracker.get("url"):
            shown.append(Cell(str(url)))
    if facts.get("fromBacklog"):
        shown.append(Cell("Came from the backlog"))
    return shown


def _story(heading: str, header: list[str], body: list[str]) -> list[Cell | MarkdownText]:
    facts: dict[str, object] = {}
    extra = []
    words = []
    notes = []
    for line in header:
        try:
            key, value = _history.read_fact(line.removeprefix("- "))
        except ValueError:
            extra.append(Cell(line))
            continue
        if key in _PRESENTED_FACTS and isinstance(value, dict if key == "tracker" else str):
            facts[key] = value
        else:
            extra.append(Cell(line))
    shown_headings = {f"## {_FACT_LABELS[key]}" for key in facts if key in _FACT_LABELS}
    for line in body:
        if line.startswith(">"):
            words.append(line[1:].removeprefix(" "))
        elif line not in (_history.OWNER_HEADING, f"# {facts.get('title')}") and line not in shown_headings:
            notes.append(line)

    shown: list[Cell | MarkdownText] = []
    if heading:
        outcome = facts.get("outcome")
        shown.append(Cell(f"{heading} · {_outcome(outcome)}" if isinstance(outcome, str) and outcome else heading, role="strong"))
    shown.extend(_fact_lines(facts))
    if words and words != [_history.NOT_RECORDED]:
        shown.extend([Cell("Your words", role="strong"), MarkdownText("\n".join(words), role="owner")])
    if note := "\n".join(notes).strip():
        extra.append(MarkdownText(note))
    return [*shown, *extra]


def history_lines(text: str) -> list[Cell | MarkdownText]:
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    if lines[:2] != ["---", _history.MARK]:
        return [MarkdownText("\n".join(lines))]
    if "---" not in lines[2:]:
        return [MarkdownText("\n".join(lines))]
    closing = lines.index("---", 2)
    body = lines[closing + 1 :]
    if _history.INSIDE_HEADING not in body:
        return _story("", lines[2:closing], body)

    inside = body.index(_history.INSIDE_HEADING)
    shown = _story("", lines[2:closing], body[:inside])
    shown.extend([Cell(), Cell("Inside", role="strong")])
    heading = ""
    facts: list[str] = []
    words: list[str] = []
    for index, line in enumerate(body[inside + 1 :], inside + 1):
        if line.startswith(("# ", "## ")):
            shown.extend(_story(heading, facts, words))
            return [*shown, *(Cell(line) for line in body[index:])]
        if match := _history.INSIDE_ITEM.fullmatch(line):
            shown.extend(_story(heading, facts, words))
            heading = f"{match[1]} {match[2]}" if match[1] else match[2]
            facts, words = [], []
        elif heading and line.startswith("- "):
            facts.append(line)
        else:
            words.append(line)
    shown.extend(_story(heading, facts, words))
    return shown


def history_detail(details: ProjectDetails) -> list[Cell | MarkdownText]:
    opened = details.history.opened if details.history else None
    return history_lines(opened.text) if opened and opened.text is not None else []


def history_box(details: ProjectDetails, packs: PacksByItem, today: date) -> Box:
    opened = details.history.opened if details.history else None
    content: list[Cell] = []
    for line in history_detail(details):
        if isinstance(line, MarkdownText):
            text = f"“{line.text}”" if line.role == "owner" else line.text
            content.extend(Cell(part, role=line.role) for part in text.split("\n"))
        else:
            content.append(line)
    days = history_days(details, packs, today)
    entries = []
    for day in days:
        for item in day.rows:
            gone = item.outcome == "removed"
            mark = {"goal": "◎", "milestone": "⚑", "task": "☑", "backlog": "▤"}[item.kind]
            loaded = opened is not None and item.address == f"{details.id}/history/{opened.name}"
            description = item.why
            kind = "Backlog item" if item.kind == "backlog" else item.kind.title()
            meta = " · ".join([kind, item.outcome, item.time or item.when])
            body = [Cell(meta, role="muted")]
            label = "Why it was removed" if gone else "What came out"
            if description and (item.legacy or not loaded or not any(line.role == "strong" and line.text == label for line in content)):
                body.extend([Cell(), Cell(label, role="strong"), Cell(description)])
            if loaded:
                body.extend(content or ([Cell(opened.problem, role="muted")] if opened and opened.problem else []))
            elif item.address:
                body.append(Cell("Loading…"))
            panel = None if loaded and opened and opened.missing else list_preview(item.title, body, item.packs)
            entries.append(
                BoxRow(
                    Cell(item.title, role="quiet" if gone else None),
                    Cell(item.outcome, role="quiet" if gone else "muted"),
                    [Cell("  " + (description or item.inside), role="muted")],
                    id=item.id,
                    detail=panel,
                    context=item.address,
                    mark=Cell(mark + " ", role="quiet" if gone else item.kind),
                    fit_notes=True,
                    tags=day.tags,
                    group=day.label,
                    group_date=day.date,
                    day=day.id,
                    note_value=Cell(item.time, role="muted"),
                )
            )
    problems = details.history.problems if details.history else []
    empty = "Loading…" if details.history is None else list_empty(HISTORY_EMPTY, bool(problems))
    return Box("history", Cell("History"), entries or [BoxRow(Cell(empty, role="muted"))], list_badge(len(entries), problems), filters=history_filters(days), default_filter="week")
