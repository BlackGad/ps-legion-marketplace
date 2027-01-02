import json
from calendar import day_name, month_name
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from itertools import groupby
from operator import itemgetter

from legion.console import Cell
from legion.console._list_filter import ListFilter
from legion.console._cell import CellRole
from legion.core._strategy_models import ClosedItem
from legion.reports._dashboard_goals import PreviewLine
from legion.reports._dashboard_lists import (
    ListRow,
    list_filters,
    write_day,
)
from legion.services.dashboard._models import ProjectDetails
from legion.services.strategy import _history

HISTORY_EMPTY = "No closed items."


@dataclass(frozen=True)
class MarkdownText:
    text: str
    role: CellRole | None = None


type StoryLine = Cell | MarkdownText
type HistoryLine = StoryLine | PreviewLine


@dataclass(kw_only=True)
class HistoryRow(ListRow):
    packs: list[dict[str, str]]
    day: str
    group_label: str
    group_date: str
    meta: str
    fallback: list[Cell]
    legacy: bool


def _placed(item: ClosedItem) -> tuple[str, float, ClosedItem]:
    recorded = item.finished or (datetime.fromisoformat(item.closed) if item.closed else None)
    if recorded is None:
        return item.date, float("-inf"), item
    local = recorded.astimezone()
    return local.date().isoformat(), local.timestamp(), item


def history_filters(rows: Sequence[ListRow]) -> list[ListFilter]:
    return list_filters(rows, {"today": "Today", "yesterday": "Yesterday", "week": "Week", "all": "All", "custom": "Custom range"}, without_count="custom")


def history_rows(details: ProjectDetails, today: date, packs: dict[str, dict[str, str]], content: Sequence[HistoryLine] = ()) -> list[HistoryRow]:
    if details.history is None:
        return []
    opened = details.history.opened
    headings = {line.text for line in content if isinstance(line, Cell) and line.role == "strong"}
    seen: Counter[str] = Counter()
    rows = []
    newest = sorted(map(_placed, details.history.items), key=itemgetter(0, 1), reverse=True)
    for day, placed in groupby(newest, key=itemgetter(0)):
        when = date.fromisoformat(day)
        age = (today - when).days
        label = "Today" if age == 0 else "Yesterday" if age == 1 else day_name[when.weekday()]
        tags = ("all",) + (("week",) if 0 <= age < 7 else ()) + (("today",) if age == 0 else ("yesterday",) if age == 1 else ())
        written = write_day(when, today, relative=False)
        for _, _, item in placed:
            identity = json.dumps([item.kind, item.id, item.date, item.file, item.title, item.closed, item.parent, item.why if not item.closed else ""])
            seen[identity] += 1
            name = item.file.removeprefix("history/") if item.file else ""
            legacy = item.closed is None
            outcome = _outcome(item.outcome)
            tally = item.finished.astimezone().strftime("%H:%M") if item.finished else ""
            description = item.why if item.why != _history.NOT_RECORDED else ""
            result_heading = _FACT_LABELS["reason" if outcome == "removed" else "result"]
            kind = "Backlog item" if item.kind == "backlog" else item.kind.title()
            covered = not legacy and opened and name == opened.name and result_heading in headings
            full_date = write_day(when, today, relative=False, with_year=True)
            shown_time = f"{full_date} at {tally}" if tally else full_date
            rows.append(
                HistoryRow(
                    id=f"history:{identity}:{seen[identity]}",
                    packs=[packs[key] for key in item.artifact_ids if key in packs],
                    place=f"{details.id}/history/{name}" if name else "",
                    mark=item.kind,
                    title=item.title,
                    subtitle=description or item.inside,
                    value=outcome,
                    tally=tally,
                    tags=tags,
                    group=day,
                    day=day,
                    group_label=label,
                    group_date=written,
                    meta=f"{kind} · {outcome} · {shown_time}",
                    fallback=[Cell(result_heading, role="strong"), Cell(description)] if description and not covered else [],
                    legacy=legacy,
                )
            )
    return rows


def _outcome(value: str) -> str:
    return "removed" if value in ("dropped", "removed") else value or "done"


_FACT_LABELS = {
    "result": "Result",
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


def _read_facts(header: list[str]) -> tuple[dict[str, object], list[StoryLine]]:
    facts: dict[str, object] = {}
    extra: list[StoryLine] = []
    for line in header:
        try:
            key, value = _history.read_fact(line.removeprefix("- "))
        except ValueError:
            extra.append(Cell(line))
            continue
        if key in _PRESENTED_FACTS and isinstance(value, dict if key == "tracker" else str):
            facts[key] = value
        elif key != "artifactIds":
            extra.append(Cell(line))
    return facts, extra


def _story(heading: str, header: list[str], body: list[str]) -> list[StoryLine]:
    facts, extra = _read_facts(header)
    words = []
    notes = []
    shown_headings = {f"## {_FACT_LABELS[key]}" for key in facts if key in _FACT_LABELS}
    if "result" in facts:
        shown_headings.add("## What came out")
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


def history_lines(text: str) -> list[HistoryLine]:
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    if lines[:2] != ["---", _history.MARK]:
        return [MarkdownText("\n".join(lines))]
    if "---" not in lines[2:]:
        return [MarkdownText("\n".join(lines))]
    closing = lines.index("---", 2)
    body = lines[closing + 1 :]
    if _history.INSIDE_HEADING not in body:
        return [*_story("", lines[2:closing], body)]

    inside = body.index(_history.INSIDE_HEADING)
    shown: list[HistoryLine] = [*_story("", lines[2:closing], body[:inside])]
    heading = ""
    title = ""
    kind = ""
    first = True
    facts: list[str] = []
    words: list[str] = []

    def show_part() -> None:
        nonlocal first
        if title:
            if first:
                shown.append(PreviewLine("heading", "Milestones" if kind == "milestone" else "Tasks"))
                first = False
            values, _ = _read_facts(facts)
            outcome = values.get("outcome")
            tone = _outcome(outcome) if isinstance(outcome, str) else ""
            result = values.get("reason" if tone == "removed" else "result")
            if result in (None, "", _history.NOT_RECORDED):
                result = values.get("result" if tone == "removed" else "reason")
            notes = result.split("\n") if isinstance(result, str) and result != _history.NOT_RECORDED else []
            shown.append(PreviewLine(kind, title, "in work" if tone == "active" else tone, notes, tone=tone))
        elif note := "\n".join(line for line in words if not line.startswith(">")).strip():
            shown.append(MarkdownText(note))

    for index, line in enumerate(body[inside + 1 :], inside + 1):
        if line.startswith(("# ", "## ")):
            show_part()
            return [*shown, *(Cell(line) for line in body[index:])]
        if match := _history.INSIDE_ITEM.fullmatch(line):
            show_part()
            title = match[2]
            kind = "task" if match[1] else "milestone"
            heading = f"{match[1]} {title}" if match[1] else title
            facts, words = [], []
        elif heading and line.startswith("- "):
            facts.append(line)
        else:
            words.append(line)
    show_part()
    return shown
