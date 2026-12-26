from collections.abc import Callable
from itertools import zip_longest

from rich.console import Console
from rich.text import Text

from legion.console import _style
from legion.console._box import Box
from legion.console._box_grid import BoxGrid
from legion.console._cell import Cell

type DrawCell = Callable[[Cell], Text]


def fitted(line: Text, width: int) -> Text:
    result = line.copy() if width > 0 else Text()
    if width > 0:
        result.truncate(width, overflow="ellipsis")
    return result


def padded(line: Text, width: int) -> Text:
    line = line.copy()
    line.append(" " * max(0, width - line.cell_len))
    return line


def split_line(label: Text, value: Text, width: int, console: Console) -> list[Text]:
    if not value.plain:
        return list(label.wrap(console, width, overflow="fold"))
    room = width - value.cell_len
    if room > 2 and label.cell_len < room:
        return [padded(label, room).append(value)]
    return [*label.wrap(console, width, overflow="fold"), *value.wrap(console, width, overflow="fold")]


def _box(box: Box, width: int, selected: str, draw: DrawCell, console: Console) -> list[Text]:
    if width < 8:
        cells = [box.title, box.badge, *box.intro, *(cell for row in box.rows for cell in [row.label, row.value, *row.notes])]
        return [line for cell in cells if (text := draw(cell)).plain for line in text.wrap(console, width, overflow="fold")]
    inner = width - 4
    active = bool(selected) and (selected == box.id or selected.startswith(f"{box.id}/"))
    role = "hint" if active else "owner" if box.attention else _style.BORDER
    title = draw(box.title)
    if active and selected == box.id:
        title = Text(_style.POINTER, _style.POINTER_ROLE).append(title)
    badge = fitted(draw(box.badge), inner // 2)
    title = fitted(title, width - (8 + badge.cell_len if badge.plain else 5))
    top = Text(_style.DANGER_TOP[0], role)
    if title.plain:
        top.append(_style.RULE + " ", role).append(title).append(" ")
    gap = width - top.cell_len - 1 - (badge.cell_len + 3 if badge.plain else 0)
    top.append(_style.RULE * gap, role)
    if badge.plain:
        top.append(" ").append(badge).append(" " + _style.RULE, role)
    top.append(_style.DANGER_TOP[1], role)
    body = [line for cell in box.intro for line in draw(cell).wrap(console, inner, overflow="fold")]
    if box.intro and box.rows:
        body.append(Text())
    for index, row in enumerate(box.rows):
        if index and box.separate:
            body.append(Text())
        label = draw(row.label)
        if row.id and selected == f"{box.id}/{row.id}":
            label = Text(_style.POINTER, _style.POINTER_ROLE).append(label)
        body.extend(split_line(label, draw(row.value), inner, console))
        body.extend(line for note in row.notes for line in draw(note).wrap(console, inner, overflow="fold"))
    lines = [top]
    for line in body:
        lines.append(Text(_style.VERTICAL, role).append(" ").append(padded(line, inner)).append(" ").append(_style.VERTICAL, role))
    lines.append(Text(_style.DANGER_BOTTOM[0] + _style.RULE * (width - 2) + _style.DANGER_BOTTOM[1], role))
    return lines


def draw_grid(grid: BoxGrid, width: int, layout_width: int, selected: str, draw: DrawCell, console: Console) -> list[Text]:
    columns = grid.columns
    if layout_width < grid.minimum_width or width < 16 * len(columns):
        columns = [[box for column in columns for box in column]]
    if not columns:
        return []
    base, extra = divmod(width - 2 * (len(columns) - 1), len(columns))
    widths = [base + int(index < extra) for index in range(len(columns))]
    lanes: list[list[Text]] = []
    for column, available in zip(columns, widths, strict=True):
        lane: list[Text] = []
        for box in column:
            if lane:
                lane.append(Text())
            lane.extend(_box(box, available, selected, draw, console))
        lanes.append(lane)
    return [Text("  ").join(padded(line or Text(), available) for line, available in zip(row, widths, strict=True)) for row in zip_longest(*lanes)]
