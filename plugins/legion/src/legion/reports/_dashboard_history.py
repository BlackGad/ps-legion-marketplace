import json
from calendar import month_name
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby

from legion.console import Cell, Lines, View
from legion.console._box import Box
from legion.console._box_row import BoxRow
from legion.console._cell import CellRole
from legion.reports._dashboard_artifacts import PacksByItem, pack_links, pack_notes
from legion.services.dashboard._models import ProjectDetails
from legion.services.strategy import _history


@dataclass(frozen=True)
class MarkdownText:
    text: str
    role: CellRole | None = None


@dataclass(frozen=True)
class HistoryRow:
    id: str
    item_id: str
    day: str
    kind: str
    title: str
    outcome: str
    when: str
    inside: str
    why: str
    address: str
    legacy: bool
    packs: list[dict[str, str]]


def history_months(details: ProjectDetails, packs: PacksByItem) -> dict[str, list[HistoryRow]]:
    months: dict[str, list[HistoryRow]] = {}
    if details.history is None:
        return months
    for month, items in groupby(details.history.items, key=lambda item: item.date[:7]):
        year, number = month.split("-")
        label = f"{month_name[int(number)]} {year}" if 1 <= int(number) <= 12 else month
        seen: Counter[str] = Counter()
        rows = []
        for item in items:
            identity = json.dumps([item.kind, item.id, item.date, item.file, item.title, item.closed, item.parent])
            seen[identity] += 1
            linked = packs.get(item.id, [])
            if item.kind == "milestone":
                linked = [*linked, *(pack for key, group in packs.items() if key.startswith(f"{item.id}/") for pack in group)]
            rows.append(
                HistoryRow(
                    id=f"{identity}:{seen[identity]}",
                    item_id=item.id,
                    day=item.date[8:],
                    kind=item.kind,
                    title=item.title,
                    outcome=item.outcome,
                    when=f"{int(item.date[8:])} {label}",
                    inside=item.inside,
                    why=item.why,
                    address=f"{details.id}/history/{item.file.removeprefix('history/')}" if item.file else "",
                    legacy=item.closed is None,
                    packs=linked,
                )
            )
        months[label] = rows
    return months


_FACT_LABELS = {
    "result": "What came out",
    "reason": "Why it was dropped",
    "description": "Description",
    "finished": "Finished",
    "waitingOn": "Waiting on",
    "origin": "Origin",
    "parkedBecause": "Why it was parked",
}
_PRESENTED_FACTS = {*_FACT_LABELS, "id", "kind", "title", "outcome", "closed", "tracker", "fromBacklog"}


def _fact_lines(facts: dict[str, object]) -> list[Cell | MarkdownText]:
    shown: list[Cell | MarkdownText] = []
    for key, label in _FACT_LABELS.items():
        value = facts.get(key)
        if not isinstance(value, str) or value == _history.NOT_RECORDED:
            continue
        if key == "finished":
            if value == facts.get("closed"):
                continue
            try:
                at = datetime.fromisoformat(value)
            except ValueError:
                pass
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
    for line in body:
        if line.startswith(">"):
            words.append(line[1:].removeprefix(" "))
        elif line and line not in (_history.OWNER_HEADING, f"# {facts.get('title')}"):
            extra.append(Cell(line))

    shown: list[Cell | MarkdownText] = []
    if heading:
        outcome = facts.get("outcome")
        shown.append(Cell(f"{heading} · {outcome}" if outcome else heading, role="strong"))
    shown.extend(_fact_lines(facts))
    if words and words != [_history.NOT_RECORDED]:
        shown.extend([Cell("Your words", role="strong"), MarkdownText("\n".join(words), role="owner")])
    return [*shown, *extra]


def history_lines(text: str) -> list[Cell | MarkdownText]:
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    if lines[:2] != ["---", _history.MARK]:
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


def history_boxes(details: ProjectDetails, packs: PacksByItem) -> list[Box]:
    opened = details.history.opened if details.history else None
    content: list[Cell] = []
    for line in history_detail(details):
        if isinstance(line, MarkdownText):
            content.extend(Cell(text, role=line.role) for text in line.text.split("\n"))
        else:
            content.append(line)
    boxes = []
    for month, rows in history_months(details, packs).items():
        entries = []
        for item in rows:
            title = f"{item.day}  {item.kind}  {item.title}"
            state = Cell(item.outcome, role="low") if item.outcome != "done" else Cell()
            notes = [Cell(item.inside, role="muted")] if item.inside else []
            notes.extend(pack_notes(item.packs))
            loaded = opened is not None and item.address == f"{details.id}/history/{opened.name}"
            if loaded and opened and opened.problem:
                entries.append(BoxRow(Cell(title), state, notes, id=item.id))
                continue
            body = [Cell(item.why)] if item.why and (item.legacy or not loaded) else []
            if loaded:
                body.extend(content)
            elif item.address:
                body.append(Cell("Loading…"))
            panel = View(
                [
                    Lines([Cell(item.kind.title(), role="muted"), Cell(item.title, role="strong"), Cell(f"{item.outcome} · {item.when}", role="muted")]),
                    Lines(body),
                    *pack_links(item.packs),
                ]
            )
            entries.append(BoxRow(Cell(title), state, notes, id=item.id, detail=panel, context=item.address))
        boxes.append(Box(f"history:{month}", Cell(month), entries))
    return boxes
