import json
import re
from calendar import month_name
from dataclasses import dataclass
from itertools import groupby

from legion.console import Cell, Lines, View
from legion.console._box import Box
from legion.console._box_row import BoxRow
from legion.services.dashboard._models import ProjectDetails
from legion.services.strategy._history import MARK


@dataclass(frozen=True)
class HistoryRow:
    id: str
    day: str
    kind: str
    title: str
    dropped: bool
    inside: str
    why: str
    address: str


def history_months(details: ProjectDetails) -> dict[str, list[HistoryRow]]:
    months = {}
    if details.history:
        for month, items in groupby(details.history.items, key=lambda item: item.date[:7]):
            year, number = month.split("-")
            label = f"{month_name[int(number)]} {year}" if 1 <= int(number) <= 12 else month
            months[label] = [
                HistoryRow(
                    id=item.file or f"{item.kind}:{item.id}:{item.date}",
                    day=item.date[8:],
                    kind=item.kind,
                    title=item.title,
                    dropped=item.outcome == "dropped",
                    inside=item.inside,
                    why=item.why if not item.file else "",
                    address=f"{details.id}/history/{item.file.removeprefix('history/')}" if item.file else "",
                )
                for item in items
            ]
    return months


def history_lines(text: str) -> list[Cell]:
    lines = [line.removesuffix("\r") for line in text.split("\n")]
    if lines[:2] != ["---", MARK]:
        return [Cell(line) for line in lines]
    closing = lines.index("---", 2)
    shown = []
    for number, line in enumerate(lines):
        if line.startswith(">"):
            shown.append(Cell(line[1:].removeprefix(" "), role="owner"))
        elif re.match(r"^#{1,6} ", line):
            shown.append(Cell(line.split(" ", 1)[1], role="strong"))
        elif 2 <= number < closing or line.startswith("- "):
            key, sep, value = line.removeprefix("- ").partition(": ")
            try:
                decoded = json.loads(value) if sep else None
            except ValueError:
                decoded = None
            if decoded is None:
                shown.append(Cell(line))
                continue
            label = re.sub(r"([A-Z])", r" \1", key).capitalize()
            value = decoded if isinstance(decoded, str) else json.dumps(decoded, ensure_ascii=False)
            shown.extend(Cell(part) for part in f"{label}: {value}".split("\n"))
        else:
            shown.append(Cell(line))
    return shown


def history_detail(details: ProjectDetails) -> list[Cell] | None:
    opened = details.history.opened if details.history else None
    if opened is None:
        return None
    if opened.problem is not None:
        return [Cell(opened.problem, role="low")]
    return history_lines(opened.text or "")


def history_boxes(details: ProjectDetails, content: list[Cell] | None) -> list[Box]:
    opened = details.history.opened if details.history else None
    boxes = []
    for month, rows in history_months(details).items():
        entries = []
        for item in rows:
            title = f"{item.day}  {item.kind}  {item.title}"
            state = Cell("dropped", role="low") if item.dropped else Cell()
            notes = [Cell(item.inside, role="muted")] if item.inside else []
            loaded = opened is not None and item.address == f"{details.id}/history/{opened.name}"
            body = content if loaded else [Cell("Loading…" if item.address else item.why)]
            panel = View([Lines([Cell(f"{item.kind.title()} · {item.day} {month}", role="muted"), Cell(item.title, role="strong"), state]), Lines(body or [], compact=True)])
            entries.append(BoxRow(Cell(title), state, notes, id=item.id, detail=panel, context=item.address))
        boxes.append(Box(f"history:{month}", Cell(month), entries))
    return boxes
