from collections.abc import Callable
from itertools import zip_longest

from rich.console import Console
from rich.cells import split_graphemes
from rich.text import Text

from legion.console import _style
from legion.console._box import Box
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.console._cell import Cell

type DrawCell = Callable[[Cell, int], Text]


def fitted(line: Text, width: int) -> Text:
    result = line.copy() if width > 0 else Text()
    if width > 0:
        result.truncate(width, overflow="ellipsis")
    return result


def padded(line: Text, width: int) -> Text:
    return Text().append(line).append(" " * max(0, width - line.cell_len))


def paint_box(lines: list[Text], box: list[Text], top: int, left: int, width: int) -> None:
    right = left + width
    for index, overlay in enumerate(box, top):
        if index >= len(lines):
            lines.append(Text())
        line = lines[index]
        prefix, suffix, column = 0, len(line), 0
        for start, end, size in split_graphemes(line.plain)[0]:
            if column >= right:
                suffix = start
                break
            column += size
            if column <= left:
                prefix = end
        # Blank any part of a wide glyph whose other cell was covered.
        lines[index] = padded(line[:prefix], left).append(padded(overlay, width)).append(" " * max(0, column - right)).append(line[suffix:])


def frame_lines(title: Text, body: list[Text], width: int, inline_detail: tuple[Text, list[Text]] | None = None) -> list[Text]:
    title = fitted(title, width - 12)
    lines = [Text("╭─ ", _style.BORDER).append(title).append(" " + "─" * (width - title.cell_len - 11) + " Esc ─╮", _style.BORDER)]

    def add_body(body: list[Text]) -> None:
        lines.extend(Text("│ ", _style.BORDER).append(padded(line, width - 4)).append(" │", _style.BORDER) for line in body)

    add_body(body)
    if inline_detail:
        name, content = inline_detail
        label = fitted(name, width - 6)
        lines.append(Text("├─ ", _style.BORDER).append(label).append(" " + "─" * (width - label.cell_len - 5) + "┤", _style.BORDER))
        add_body(content)
    lines.append(Text("╰" + "─" * (width - 2) + "╯", _style.BORDER))
    return lines


def right_aligned(label: Text, value: Text, width: int) -> Text:
    if not value.plain:
        return fitted(label, width)
    value = fitted(value, max(1, width - 2))
    room = width - value.cell_len
    return padded(fitted(label, room - 1), room).append(value)


def _wrapped(cell: Cell, width: int, draw: DrawCell, console: Console) -> list[Text]:
    text = draw(cell, width)
    indent = min(len(text.plain) - len(text.plain.lstrip(" ")), width - 1)
    lines = [Text(" " * indent).append(line) for line in text[indent:].wrap(console, width - indent, overflow="fold")]
    if cell.line_limit is not None and len(lines) > cell.line_limit:
        lines = lines[: cell.line_limit]
        lines[-1] = fitted(lines[-1].append("…"), width)
    return lines


def _timeline(box: Box, width: int, selected: str, draw: DrawCell) -> list[Text]:
    strip, names, states = Text(), Text(), Text()
    step = width // len(box.rows)
    for index, row in enumerate(box.rows):
        strip.append(draw(row.mark, step)[:1])
        if index < len(box.rows) - 1:
            strip.append(" ").append("━" * (step - 3), "done" if row.value.role == "done" else "line").append(" ")
        label = draw(row.label, step)
        if row.id and selected == f"{box.id}/{row.id}":
            label = Text().append(_style.POINTER, _style.POINTER_ROLE).append(label)
        names.append(padded(fitted(label, step - 1), step))
        states.append(padded(fitted(draw(row.value, step), step - 1), step))
    return [strip, names, states]


def _rows(box: Box, inner: int, selected: str, draw: DrawCell, console: Console) -> tuple[list[Text], int, set[int]]:
    lines, pointed, joins = _body_rows(box, inner, selected, draw, console)
    if box.footer:
        if not box.timeline:
            lines.append(Text())
        if selected == f"{box.id}/{box.footer.id}":
            pointed = len(lines)
        lines.append(fitted(draw(box.footer.label, inner), inner))
    return lines, pointed, joins


def _append_group(lines: list[Text], box: Box, row: BoxRow, width: int) -> set[int]:
    if row.group_date:
        heading = fitted(Text(row.group, "strong").append(" " + row.group_date, "muted"), width - 4)
        index = len(lines)
        lines.append(Text("─ ", _style.BORDER).append(heading).append(" " + _style.RULE * (width - heading.cell_len - 3), _style.BORDER))
        return {index}
    lines.extend([Text(), fitted(Text(f"{row.group} · {sum(item.group == row.group for item in box.rows)}", "muted"), width)])
    return set()


def _body_rows(box: Box, inner: int, selected: str, draw: DrawCell, console: Console) -> tuple[list[Text], int, set[int]]:
    if box.timeline and box.rows and inner >= max(74, 15 * len(box.rows), len(box.rows) * (max(len(row.value.text) for row in box.rows) + 1)):
        return _timeline(box, inner, selected, draw), -1, set()
    lines: list[Text] = []
    pointed = -1
    joins: set[int] = set()
    for index, row in enumerate(box.rows):
        new_group = bool(row.group and (not index or (row.group, row.day) != (box.rows[index - 1].group, box.rows[index - 1].day)))
        if new_group:
            joins.update(_append_group(lines, box, row, inner))
        between = box.is_list and index and row.id and selected not in (f"{box.id}/{row.id}", f"{box.id}/{box.rows[index - 1].id}")
        if (row.above == "line" or between) and not (new_group and row.group_date):
            lines.append(Text(_style.RULE * inner, _style.BORDER))
        elif index and box.separate and row.above != "nothing":
            lines.append(Text())
        label = draw(row.label, inner)
        if box.timeline or row.mark.text:
            label = draw(row.mark, inner).append(label)
        if box.attention:
            label.stylize("bold")
        if row.id and selected == f"{box.id}/{row.id}":
            pointed = len(lines)
        compact = inner < row.compact_below
        value = row.compact_value if compact and row.compact_value is not None else row.value
        if row.wrap_value and label.cell_len + 1 + draw(value, inner).cell_len > inner:
            lines.extend([fitted(label, inner), *_wrapped(value, inner, draw, console)])
        else:
            lines.append(right_aligned(label, draw(value, inner), inner))
        notes = row.compact_notes if compact and row.compact_notes is not None else row.notes
        if row.columns:
            guardian, account = (draw(cell, inner) for cell in row.columns)
            if inner >= 67:
                meta_width = min(20, inner // 5)
                label_width = inner - 2 * meta_width - 12
                columns = padded(fitted(label, label_width - 1), label_width)
                columns.append(padded(fitted(guardian, meta_width - 1), meta_width))
                columns.append(padded(fitted(account, meta_width - 1), meta_width))
                lines[-1] = right_aligned(columns, draw(value, inner), inner)
            elif guardian.plain or account.plain:
                notes = [*notes, Cell("  ", parts=[row.columns[0], Cell(" · "), row.columns[1]])]
        for note in () if box.timeline else notes:
            lines.extend([right_aligned(draw(note, inner), draw(row.note_value, inner), inner)] if row.fit_notes else _wrapped(note, inner, draw, console))
    return lines, pointed, joins


def _box(box: Box, width: int, selected: str, draw: DrawCell, console: Console) -> list[Text]:
    if not box.framed:
        lines, pointed, _ = _rows(box, width - 2, selected, draw, console)
        if lines and selected == box.id:
            pointed = 0
        if pointed >= 0:
            lines[pointed] = Text(_style.POINTER, _style.POINTER_ROLE).append(lines[pointed])
        return lines
    if width < 8:
        return _narrow_box(box, width, selected, draw)
    inner = width - 4
    active = bool(selected) and (selected == box.id or selected.startswith(f"{box.id}/"))
    role = _style.BORDER
    if box.attention:
        role = "owner" if console.color_system in {"standard", "windows"} else "needs_frame"
    title = draw(box.title, inner)
    title.stylize("bold" if box.title.role else "box_title")
    if active and not box.title.role:
        title.stylize("hint")
    if active and selected == box.id:
        title = Text().append(_style.POINTER, _style.POINTER_ROLE).append(title)
    badge = fitted(draw(box.badge, inner), inner - 12 if box.timeline else inner // 2)
    if box.badge.role is None:
        badge.stylize("box_title")
    title_width = width - (8 + badge.cell_len if badge.plain else 5)
    intro = box.intro
    title = fitted(title, title_width)
    top = Text().append(_style.DANGER_TOP[0], role)
    if title.plain:
        top.append(_style.RULE + " ", role).append(title).append(" ")
    gap = width - top.cell_len - 1 - (badge.cell_len + 3 if badge.plain else 0)
    top.append(_style.RULE * gap, role)
    if badge.plain:
        top.append(" ").append(badge).append(" " + _style.RULE, role)
    top.append(_style.DANGER_TOP[1], role)
    body = [line for cell in intro for line in _wrapped(cell, inner, draw, console)]
    if box.intro and box.rows:
        body.append(Text())
    rows, pointed, joins = _rows(box, inner, selected, draw, console)
    if pointed >= 0:
        pointed += len(body)
    first_row = len(body)
    body.extend(rows)
    lines = [top]
    for index, line in enumerate(body):
        if index - first_row in joins:
            lines.append(Text("├", role).append(line).append(_style.RULE * 2 + "┤", role))
            continue
        # The pointer stands in the padding, so a row keeps its place.
        margin = Text().append(_style.POINTER.strip(), _style.POINTER_ROLE) if index == pointed else Text(" ")
        lines.append(Text().append(_style.VERTICAL, role).append(margin).append(padded(line, inner)).append(" ").append(_style.VERTICAL, role))
    lines.append(Text(_style.DANGER_BOTTOM[0] + _style.RULE * (width - 2) + _style.DANGER_BOTTOM[1], role))
    return lines


def _narrow_box(box: Box, width: int, selected: str, draw: DrawCell) -> list[Text]:
    cells = [box.title, box.badge, *box.intro, *(cell for row in box.rows for cell in [row.label, row.value, *row.notes])]
    cells.extend([box.footer.label] if box.footer else [])
    lines = [fitted(text, width) for cell in cells if (text := draw(cell, width)).plain]
    if lines and box.popup_accounts and selected == box.id:
        lines[0] = fitted(Text(_style.POINTER, _style.POINTER_ROLE).append(lines[0]), width)
    return lines


def grid_columns(grid: BoxGrid, width: int, layout_width: int) -> list[list[Box]]:
    if layout_width < grid.minimum_width or width < 14 * len(grid.columns):
        return [[box for column in grid.columns for box in column]]
    return grid.columns


def draw_grid(grid: BoxGrid, width: int, layout_width: int, selected: str, draw: DrawCell, console: Console) -> list[Text]:
    if grid.box_width:
        return _box_rows(grid, width, selected, draw, console)
    columns = grid_columns(grid, width, layout_width)
    if not columns:
        return []
    base, extra = divmod(width - 2 * (len(columns) - 1), len(columns))
    widths = [base + int(index < extra) for index in range(len(columns))]
    if len(columns) == 2 and grid.left_percent != 50:
        left = (width - 2) * grid.left_percent // 100
        widths = [left, width - 2 - left]
    lanes: list[list[Text]] = []
    for column, available in zip(columns, widths, strict=True):
        lane: list[Text] = []
        for box in column:
            if lane:
                lane.append(Text())
            lane.extend(_box(box, available, selected, draw, console))
        lanes.append(lane)
    return [Text("  ").join(padded(line or Text(), available) for line, available in zip(row, widths, strict=True)) for row in zip_longest(*lanes)]


def boxes_per_row(grid: BoxGrid, width: int) -> int:
    return max(1, (width + 2) // (grid.box_width + 2))


def _box_rows(grid: BoxGrid, width: int, selected: str, draw: DrawCell, console: Console) -> list[Text]:
    boxes = [box for column in grid.columns for box in column]
    if not boxes:
        return []
    count = min(len(boxes), boxes_per_row(grid, width))
    available = min(grid.box_width, (width - 2 * (count - 1)) // count)
    rendered = [_box(box, available, selected, draw, console) for box in boxes]
    padding = Text("│", style=_style.BORDER).append(" " * (available - 2)).append("│", style=_style.BORDER)
    lines: list[Text] = []
    for start in range(0, len(boxes), count):
        row = rendered[start : start + count]
        height = max(map(len, row))
        for box in row:
            box[-1:-1] = [padding] * (height - len(box))
        if lines:
            lines.append(Text())
        lines.extend(Text("  ").join(padded(line, available) for line in cells) for cells in zip(*row, strict=True))
    return lines
