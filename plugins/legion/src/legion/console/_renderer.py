import re
from collections.abc import Mapping
from dataclasses import replace
from io import StringIO
from math import ceil
from typing import Literal, TextIO
from unicodedata import category

from rich.cells import cell_len, set_cell_size
from rich.color import Color, ColorSystem
from rich.console import Console
from rich.markdown import Markdown as RichMarkdown
from rich.style import Style
from rich.text import Text
from rich.theme import Theme

from legion.console import _style
from legion.console._box_drawing import draw_grid, fitted, frame_lines
from legion.console._box_grid import BoxGrid
from legion.console._cell import Cell
from legion.console._danger_box import DangerBox
from legion.console._facts import Facts
from legion.console._lines import Lines
from legion.console._list_piece import ListPiece
from legion.console._problem import Problem
from legion.console._section import Section
from legion.console._table import Table
from legion.console._view import Gutter, Markdown, View

_TEXT_BREAKS = str.maketrans(dict.fromkeys("\t\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029", " "))
_THEME = Theme(_style.COLORS)
_STANDARD_THEME = Theme(_style.COLORS_16, inherit=False)
# Rich caches a style's first ANSI encoding, so each palette needs its own colours.
_PALETTE_THEME = Theme(
    {
        role: Style(
            color=style.color.downgrade(ColorSystem.EIGHT_BIT) if style.color else None,
            bgcolor=style.bgcolor.downgrade(ColorSystem.EIGHT_BIT) if style.bgcolor else None,
            bold=style.bold,
            italic=style.italic,
        )
        for role, style in ((role, Style.parse(value)) for role, value in _style.COLORS.items())
    }
)
_WORD = re.compile(r"\S+")
ScreenColors = Literal["truecolor", "256", "standard"]


def _separate(piece: object, previous: object, *, screen: bool) -> bool:
    return (
        isinstance(piece, (Section, Facts, BoxGrid))
        or (screen and isinstance(previous, Section) and isinstance(piece, (ListPiece, Table)))
        or (isinstance(piece, Problem) and isinstance(previous, Problem))
        or (isinstance(piece, Lines) and not piece.compact and isinstance(previous, (ListPiece, BoxGrid)))
    )


def _text(value: str, style: str = "") -> Text:
    value = value.replace("\r\n", "\n").translate(_TEXT_BREAKS)
    return Text("".join(char for char in value if category(char) not in {"Cc", "Cf"}), style=style)


def _cell_text(cell: Cell, console: Console, *, tight: bool = False, bars: bool = True, width: int | None = None) -> Text:
    if (tight and cell.hide_when_tight) or (not bars and cell.hide_without_bar):
        return Text()
    if cell.progress is not None:
        length = width if width is not None else 20
        filled = int(length * cell.progress)
        return Text().append("━" * filled, cell.role).append("━" * (length - filled), _style.BORDER)
    value = cell.text
    if tight and cell.role == "title" and cell_len(value) > _style.COMPACT_TITLE_WIDTH:
        value = set_cell_size(value, _style.COMPACT_TITLE_WIDTH - 1).rstrip() + _style.ELLIPSIS
    tool_color = cell.tool_color_16 if console.color_system in {"standard", "windows"} else cell.tool_color
    if tool_color and console.color_system == "256":
        tool_color = f"color({Color.parse(tool_color).downgrade(ColorSystem.EIGHT_BIT).number})"
    bullet = ""
    if cell.mark:
        mark = cell.fallback if console.color_system is None and cell.fallback is not None else _style.MARKS[cell.mark]
        if cell.mark == "account" and console.color_system is not None and not tool_color and cell.fallback:
            mark += f" {cell.fallback}"
        if cell.mark == "bullet" and value:
            bullet = mark * cell.repeat + " "
        else:
            spacing = " " if cell.mark == "add" and value else ""
            value = mark * cell.repeat + spacing + value if mark else ""
    style = "" if cell.role == "title" else cell.role or ""
    text = _text(value, tool_color or style)
    if bullet:
        text = Text().append(_text(bullet, _style.NOTE)).append(text)
    for part in cell.parts:
        text.append(_cell_text(part, console, tight=tight, bars=bars))
    return text


def _cell_lines(cell: Cell, console: Console, *, tight: bool = False, bars: bool = True) -> list[Text]:
    return [_cell_text(part, console, tight=tight, bars=bars) for part in [cell, *cell.below]]


def _physical_rows(cells: list[list[Text]]) -> list[list[Text]]:
    return [[cell[index] if index < len(cell) else Text() for cell in cells] for index in range(max(map(len, cells), default=0))]


def _placed(row: list[Text], starts: list[int], edge: int | None) -> Text:
    # Put each cell at the start of its column. With an edge, the last column ends there.
    line = Text()
    for index, (cell, start) in enumerate(zip(row, starts, strict=True)):
        if cell.plain:
            column = edge - cell.cell_len if edge is not None and index == len(row) - 1 else start
            line.append(" " * max(2 if line.plain else 0, column - line.cell_len)).append(cell)
    line.rstrip()
    return line


def _word_ellipsis(line: Text, width: int) -> Text:
    if cell_len(line.plain) <= width:
        return line
    end = 0
    bullet = _style.MARKS["bullet"] + " "
    start = len(bullet) if line.plain.startswith(bullet) else 0
    for word in _WORD.finditer(line.plain, start):
        if cell_len(line.plain[: word.end()]) >= width:
            break
        end = word.end()
    if end:
        return line[:end].append(_style.ELLIPSIS)
    shortened = line.copy()
    shortened.truncate(width - 1, overflow="crop")
    shortened.rstrip()
    return shortened.append(_style.ELLIPSIS)


def _widths(headers: list[Text], blocks: list[list[list[Text]]]) -> list[int]:
    rows = [row for block in blocks for row in block]
    if headers:
        rows.insert(0, headers)
    return [max(cell_len(cell.plain) for cell in column) for column in zip(*rows, strict=True)]


def _bordered(headers: list[Text], blocks: list[list[list[Text]]], widths: list[int]) -> list[Text]:
    rules = [_style.RULE * (size + 2) for size in widths]
    lines = [Text(_style.TOP[0] + _style.TOP[1].join(rules) + _style.TOP[2], style=_style.BORDER)]
    for block in [[headers], *blocks]:
        if len(lines) > 1:
            lines.append(Text(_style.MIDDLE[0] + _style.MIDDLE[1].join(rules) + _style.MIDDLE[2], style=_style.BORDER))
        for row in block:
            line = Text().append(_style.VERTICAL, _style.BORDER)
            for cell, size in zip(row, widths, strict=True):
                line.append(" ").append(cell).append(" " * (size - cell_len(cell.plain) + 1)).append(_style.VERTICAL, _style.BORDER)
            lines.append(line)
    lines.append(Text(_style.BOTTOM[0] + _style.BOTTOM[1].join(rules) + _style.BOTTOM[2], style=_style.BORDER))
    return lines


def _field_lines(header: Text, field: Text, label_width: int, indent: str, width: int | None, console: Console) -> list[Text]:
    padding = " " * (label_width - cell_len(header.plain) + 2)
    fact = Text(indent).append(header).append(padding).append(field)
    if width is None or cell_len(fact.plain) <= width:
        return [fact]
    value_indent = indent + "   " if width >= len(indent) + 5 else indent
    labels = [Text(indent).append(line) for line in header.wrap(console, width - len(indent), overflow="fold")]
    values = [Text(value_indent).append(line) for line in field.wrap(console, width - len(value_indent), overflow="fold")]
    return labels + values


def _stacked(headers: list[Text], blocks: list[list[list[Cell]]], width: int, console: Console, *, tight: bool = True) -> list[Text]:
    lines: list[Text] = []
    indent = "   " if width >= 12 else ""
    field_headers = headers[1:]
    label_width = max((cell_len(header.plain) for header in field_headers), default=0)
    for block in blocks:
        if lines:
            lines.append(Text())
        for row in block:
            label = _cell_text(row[0], console, tight=tight)
            if label.plain:
                lines.extend(label.wrap(console, width, overflow="fold"))
            for header, cell in zip(field_headers, row[1:], strict=True):
                bars = width >= len(indent) + label_width + 20
                value, *below = _cell_lines(cell, console, tight=tight, bars=bars)
                if not value.plain:
                    continue
                start = len(value.plain) - len(value.plain.lstrip())
                field = value[start:]
                if cell.group_message:
                    message_indent = indent if label.plain else ""
                    lines.extend(Text(message_indent).append(line) for line in field.wrap(console, width - len(message_indent), overflow="fold"))
                    continue
                if cell.word_limit:
                    available = width - len(indent) - label_width - 2
                    if available >= 4:
                        field = _word_ellipsis(field, available)
                lines.extend(_field_lines(header, field, label_width, indent, width, console))
                for continuation in below:
                    if not continuation.plain:
                        continue
                    offset = len(indent) + label_width + 2
                    needed = 4 if cell.word_limit else cell_len(continuation.plain)
                    if width - offset < needed:
                        offset = min(len(indent) + 3, max(0, width - 2))
                    if cell.word_limit:
                        lines.append(Text(" " * offset).append(_word_ellipsis(continuation, width - offset)))
                    else:
                        lines.extend(Text(" " * offset).append(line) for line in continuation.wrap(console, width - offset, overflow="fold"))
            for continuation in row[0].below:
                lines.extend(_cell_text(continuation, console, tight=tight).wrap(console, width, overflow="fold"))
    return lines


class Renderer:
    def __init__(self, *, width: int | None = None, color: bool = False, screen_colors: ScreenColors = "truecolor", selected: str = "", layout_width: int | None = None) -> None:
        # Two columns can hold one wide glyph.
        self.width = max(2, width) if width is not None else None
        self.color = color
        self.screen_colors: ScreenColors = screen_colors
        self.selected = selected
        self.layout_width = layout_width

    def write(self, view: View, output: TextIO, *, screen: bool = False) -> None:
        console = self._console(output, screen=screen)
        lines = self._draw_view(view, console, screen=screen)
        if lines:
            console.print(Text("\n").join(lines), soft_wrap=True)

    def html(self, view: View) -> str:
        # The same drawing as in a terminal, as one page that loads nothing. Rich escapes each value.
        console = self._console(StringIO(), screen=True)
        console.record = True
        text = Text("\n").join(self._draw_view(view, console, screen=True))
        console.print(text if self.color else Text(text.plain), soft_wrap=True)
        return console.export_html(code_format=_style.HTML_PAGE)

    def inline(self, cells: list[Cell]) -> str:
        output = StringIO()
        console = self._console(output, screen=True)
        text = Text().join(_cell_text(cell, console) for cell in cells)
        console.print(Text("\n").join(self._wrap(text, console)), soft_wrap=True)
        return output.getvalue().removesuffix("\n")

    def screen_lines(self, view: View) -> list[Text]:
        return self._draw_view(view, self._console(StringIO(), screen=True), screen=True)

    def screen_cell(self, cell: Cell) -> Text:
        return _cell_text(cell, self._console(StringIO(), screen=True))

    def screen_text(self, lines: list[Text]) -> str:
        output = StringIO()
        self._console(output, screen=True).print(Text("\n").join(lines), soft_wrap=True)
        return output.getvalue()

    def rule(self) -> str:
        return self.inline([Cell(_style.RULE * (self.width or 0), role="line")])

    def choice_rows(self, piece: ListPiece, compact_columns: list[int]) -> list[str]:
        output = StringIO()
        console = self._console(output, screen=True)
        lines = self._aligned_rows(piece, console)
        if lines is None:
            if piece.headers and not compact_columns:
                assert self.width is not None
                labels = [_text(header, _style.HEADER) for header in piece.headers]
                lines = [[Text()], *(_stacked(labels, [[row]], self.width, console, tight=False) for row in piece.rows)]
            else:
                lines = [[line] for line in self._compact_choices(piece, compact_columns, console)]
        if self.width is not None and self.width > 2 and not piece.headers:
            self._stack_wide_rows(piece, lines, console)
            for index, row in enumerate(piece.rows):
                if len(row) == 1 and row[0].mark == "bullet" and (indent := cell_len(_style.MARKS["bullet"]) + 1) < self.width:
                    text = lines[index][0]
                    wrapped = text.wrap(console, self.width, overflow="fold")
                    if len(wrapped) > 1:
                        target = ceil((cell_len(text.plain) - indent) / len(wrapped))
                        width = max(1, min(self.width - indent, target + indent))
                        balanced = text[indent:].wrap(console, width, overflow="fold")
                        if len(balanced) > len(wrapped):
                            balanced = text[indent:].wrap(console, self.width - indent, overflow="fold")
                        lines[index] = [text[:indent].append(balanced[0]), *(Text(" " * indent).append(line) for line in balanced[1:])]
        result = []
        for row in lines:
            if self.width is not None:
                for line in row:
                    line.truncate(self.width, overflow="ellipsis")
            console.print(Text("\n").join(row), soft_wrap=True)
            result.append(output.getvalue().removesuffix("\n"))
            output.seek(0)
            output.truncate()
        return result

    def _compact_choices(self, piece: ListPiece, columns: list[int], console: Console) -> list[Text]:
        assert self.width is not None
        if not columns:
            return [Text("  ").join(_cell_text(cell, console, tight=True) for cell in row) for row in [[Cell(label, role="column") for label in piece.headers], *piece.rows]]
        first, title, last = columns
        headers = [_text(label, _style.HEADER) for label in piece.headers]
        rows = [headers]
        rows.extend([_cell_text(cell, console, tight=index != title or cell.word_limit) for index, cell in enumerate(row)] for row in piece.rows)
        widths = _widths(headers, [rows[1:]])
        if any(row[first].word_limit for row in piece.rows):
            widths[first] = min(widths[first], max(1, self.width - widths[title] - widths[last] - 4))
        middle = self.width - widths[first] - widths[last] - 4
        lines = []
        for index, row in enumerate(rows):
            if not row[first] and not row[title]:
                lines.append(Text())
                continue
            row[first].truncate(widths[first], overflow="ellipsis")
            line = Text().append(row[first])
            if middle > 0:
                action = row[last]
                spare = widths[last] + 2 if not action and index and piece.rows[index - 1][title].word_limit else 0
                row[title].truncate(middle + spare, overflow="ellipsis", pad=bool(action))
                line.append(" " * (widths[first] - cell_len(row[first].plain) + 2)).append(row[title])
                if action:
                    line.append("  ").append(action)
            elif self.width > widths[first] + 2:
                line.append("  ").append(row[title])
            lines.append(line)
        return lines

    def _console(self, output: TextIO, *, screen: bool) -> Console:
        console = Console(
            file=output,
            force_terminal=self.color,
            force_jupyter=False,
            color_system=(self.screen_colors if screen else "auto") if self.color else None,
            legacy_windows=None if self.color and not screen else False,
            theme=_THEME,
        )
        if console.color_system in {"standard", "windows"}:
            console.push_theme(_STANDARD_THEME)
        elif console.color_system == "256":
            console.push_theme(_PALETTE_THEME)
        return console

    def _draw_frame(self, view: View, console: Console, outer_width: int, *, screen: bool) -> list[Text]:
        width = outer_width - 4
        inner = Renderer(width=width, selected=self.selected)
        full_title = _text(view.frame_title, "box_title")
        title = fitted(full_title, width - 7)
        stop = len(view.pieces) - view.frame_tail
        body = inner._draw_view(replace(view, frame_title="", inline_detail=None, pieces=view.pieces[:stop]), console, screen=screen)
        if view.repeat_cut_title and title.plain != full_title.plain:
            body = [*inner._wrap(_text(view.frame_title), console), Text(), *body]
        inline = None
        if view.inline_detail:
            label, opened = view.inline_detail
            inline = _cell_text(label, console), inner._draw_view(opened, console, screen=screen)
        tail = [Text(), *self._draw_view(View(view.pieces[stop:]), console, screen=screen)] if view.frame_tail else []
        return [*frame_lines(title, body, outer_width, inline), *tail]

    def _draw_view(self, view: View, console: Console, *, screen: bool) -> list[Text]:
        if view.frame_title and self.width and self.width >= 14:
            return self._draw_frame(view, console, self.width, screen=screen)
        lines = self._draw_pieces(view, console, screen=screen)
        if view.inline_detail:
            label, opened = view.inline_detail
            lines.extend([_cell_text(label, console), *self._draw_view(opened, console, screen=screen)])
        return lines

    def _draw_pieces(self, view: View, console: Console, *, screen: bool) -> list[Text]:
        lines: list[Text] = []
        headings: list[Text] = []
        previous = None
        if view.header:
            lines.append(self._header())
        for piece in view.pieces:
            if _separate(piece, previous, screen=screen) and lines and lines[-1].plain:
                lines.append(Text())
            if isinstance(piece, Section):
                title = _cell_text(piece.title, console) if isinstance(piece.title, Cell) else _text(piece.title, _style.SECTION)
                title_lines = self._wrap(title, console)
                lines.extend(title_lines)
                headings.append(title_lines[-1])
            elif isinstance(piece, ListPiece):
                lines.extend(self._draw_list(piece, console))
            elif isinstance(piece, Lines):
                lines.extend(self._draw_lines(piece, console))
            elif isinstance(piece, Markdown):
                text = "\n".join(_text(line).plain for line in piece.text.expandtabs(4).splitlines())
                options = console.options.update(width=self.width or console.width)
                rendered = console.render_lines(RichMarkdown(text, hyperlinks=False), options, pad=False)
                lines.extend(Text.assemble(*((segment.text, segment.style or "") for segment in line if not segment.control)) for line in rendered)
            elif isinstance(piece, Gutter):
                lines.extend(self._draw_gutter(piece, console, screen=screen))
            elif isinstance(piece, Facts):
                lines.extend(self._draw_facts(piece.values, self.width, console, indent=piece.indent))
            elif isinstance(piece, DangerBox):
                lines.extend(self._draw_danger(piece, console))
            elif isinstance(piece, Problem):
                lines.extend(self._wrap(_text(piece.message, "danger"), console))
                lines.extend(self._wrap(_text("Fix: ", _style.NOTE).append(_text(piece.fix, "running")), console))
            elif isinstance(piece, BoxGrid):
                lines.extend(draw_grid(piece, self.width or 100, self.layout_width or self.width or 100, self.selected, lambda cell, width: _cell_text(cell, console, width=width), console))
            else:
                lines.extend(self._draw_table(piece, console))
            previous = piece
        if view.note:
            note = _cell_text(view.note, console) if isinstance(view.note, Cell) else _text(view.note, _style.NOTE)
            lines.extend(self._wrap(note, console))
        for line in lines:
            line.rstrip()
        self._extend_headings(headings, lines)
        return lines

    def _extend_headings(self, headings: list[Text], lines: list[Text]) -> None:
        edge = self.width if self.width is not None else max((cell_len(line.plain) for line in lines), default=0)
        for heading in headings:
            available = edge - cell_len(heading.plain) - 1
            if available > 0:
                heading.append(" ").append(_style.RULE * available, _style.BORDER)

    def _header(self) -> Text:
        width = self.width or 80
        name = _style.WIDE_NAME if width >= 17 else _style.NARROW_NAME
        header = Text(_style.DIAMOND, style="owner").append(" ").append(name, "name")
        if width > 17:
            header.append(" ").append(_style.DOUBLE_RULE * (width - cell_len(header.plain)), "name")
        header.truncate(width)
        return header

    def _draw_facts(self, facts: Mapping[str, str | Cell], width: int | None, console: Console, *, indent: str = "") -> list[Text]:
        labels = [_text(label, _style.HEADER) for label in facts]
        label_width = max((cell_len(label.plain) for label in labels), default=0)
        lines = []
        for label, value in zip(labels, facts.values(), strict=True):
            parts = _cell_lines(value, console) if isinstance(value, Cell) else [_text(part) for part in value.splitlines() or [""]]
            for index, part in enumerate(parts):
                lines.extend(_field_lines(label if index == 0 else Text(), part, label_width, indent if width is None or width > len(indent) + 1 else "", width, console))
        return lines

    def _draw_danger(self, box: DangerBox, console: Console) -> list[Text]:
        width = min(self.width or _style.DANGER_WIDTH, _style.DANGER_WIDTH)
        inner = max(2, width - 4)
        title = _text(box.title, "danger")
        top = Text(_style.DANGER_TOP[0], style="danger")
        body = [Text()]
        if cell_len(title.plain) + 3 <= inner:
            top.append(_style.RULE + " ").append(title).append(" ")
        else:
            body.extend(title.wrap(console, inner, overflow="fold"))
            body.append(Text())
        top.append(_style.RULE * (width - 1 - cell_len(top.plain))).append(_style.DANGER_TOP[1])
        body.extend(self._draw_facts(box.facts, inner, console))
        if box.more_facts:
            body.append(Text())
            if box.more_label:
                label = _text(f"{_style.RULE * 2} {box.more_label}", _style.NOTE)
                spare = inner - cell_len(label.plain) - 1
                if spare > 0:
                    label.append(" " + _style.RULE * spare)
                body.extend(label.wrap(console, inner, overflow="fold"))
            body.extend(self._draw_facts(box.more_facts, inner, console))
        body.append(Text())
        body.extend(_text(box.last_line, "danger").wrap(console, inner, overflow="fold"))
        if width < 6:
            return body
        lines = [top]
        for line in body:
            row = Text().append(_style.VERTICAL, "danger").append(" ").append(line)
            row.append(" " * (inner - cell_len(line.plain) + 1)).append(_style.VERTICAL, "danger")
            lines.append(row)
        lines.append(Text(_style.DANGER_BOTTOM[0] + _style.RULE * (width - 2) + _style.DANGER_BOTTOM[1], style="danger"))
        return lines

    def _wrap(self, text: Text, console: Console) -> list[Text]:
        width = self.width
        if width is None or cell_len(text.plain) <= width:
            return [text]
        spaces = len(text.plain) - len(text.plain.lstrip(" "))
        indent = " " * min(spaces, width // 2, width - 2)
        return [Text(indent).append(line) for line in text[spaces:].wrap(console, width - len(indent), overflow="fold")]

    def _draw_lines(self, piece: Lines, console: Console) -> list[Text]:
        if piece.lines:
            return [line for value in piece.lines for line in self._wrap(_cell_text(value, console, width=self.width) if isinstance(value, Cell) else _text(value), console)]
        return self._wrap(_text(piece.empty, _style.NOTE), console) if piece.empty else []

    def _draw_gutter(self, piece: Gutter, console: Console, *, screen: bool) -> list[Text]:
        first, rest = (_cell_text(cell, console) for cell in (piece.first, piece.rest))
        gutter = max(first.cell_len, rest.cell_len)
        if self.width is not None and self.width < gutter + 2:
            return self._draw_view(piece.view, console, screen=screen)
        inner = Renderer(width=self.width - gutter if self.width is not None else None, selected=self.selected)
        return [Text().append(rest if index else first).append(line) for index, line in enumerate(inner._draw_view(piece.view, console, screen=screen))]

    def _draw_list(self, piece: ListPiece, console: Console) -> list[Text]:
        if piece.opener and piece.opener.id == self.selected and self.width and self.width > 2:
            inner = Renderer(width=self.width - 1)
            return [Text(" ").append(line) if index else Text().append("❯", _style.POINTER_ROLE).append(line) for index, line in enumerate(inner._draw_list(piece, console))]
        if not piece.rows:
            return self._wrap(_text(piece.empty, _style.NOTE), console) if piece.empty else []
        if (aligned := self._aligned_rows(piece, console)) is not None:
            if not piece.headers:
                self._stack_wide_rows(piece, aligned, console)
            lines = aligned[0] if piece.headers else []
            for index, row in enumerate(aligned[1:] if piece.headers else aligned):
                if piece.separate_rows and index:
                    lines.append(Text())
                lines.extend(row)
            return lines
        assert self.width is not None
        return _stacked([_text(header, _style.HEADER) for header in piece.headers], [[row] for row in piece.rows], self.width, console, tight=False)

    def _stack_wide_rows(self, piece: ListPiece, lines: list[list[Text]], console: Console) -> None:
        if self.width is None:
            return
        for index, row in enumerate(piece.rows):
            placed = lines[index]
            if len(row) < 2 or all(line.cell_len <= self.width for line in placed):
                continue
            first, *details = placed
            if len(row) == 2 and row[1].wrap_below and first.cell_len <= self.width:
                wrapped = [first]
                for detail in details:
                    indent = len(detail.plain) - len(detail.plain.lstrip(" "))
                    wrapped.extend(Text(" " * indent).append(line) for line in detail[indent:].wrap(console, self.width - indent, overflow="fold"))
                lines[index] = wrapped
            else:
                lines[index] = _stacked([Text()] * len(row), [[row]], self.width, console, tight=False)

    def _aligned_rows(self, piece: ListPiece, console: Console) -> list[list[Text]] | None:
        headers = [_text(header, _style.HEADER) for header in piece.headers]
        columns = max(map(len, piece.rows), default=len(headers))
        for tight in (False, True):
            rows = []
            widths = [header.cell_len for header in headers] or [0] * columns
            for row in piece.rows:
                cells = [_cell_lines(cell, console, tight=tight) for cell in row]
                for index, lines in enumerate(cells):
                    widths[index] = max(widths[index], *(line.cell_len for line in lines))
                cells.extend([] for _ in range(columns - len(row)))
                rows.append(cells)
            if self.width is None:
                break
            for index in range(columns):
                right_aligned_label = index == 0 and piece.right_state and not headers and columns == 2
                wrap_label = right_aligned_label and any(row and row[0].wrap_below for row in piece.rows)
                if wrap_label or any(row[index].word_limit for row in piece.rows if index < len(row)):
                    available = self.width - sum(widths) + widths[index] - 2 * (len(widths) - 1)
                    minimum = 1 if right_aligned_label else 16
                    widths[index] = min(widths[index], max(minimum, cell_len(headers[index].plain) if headers else 0, available))
                    for row in rows:
                        if wrap_label and widths[index]:
                            row[index] = [part for line in row[index] for part in line.wrap(console, widths[index], overflow="fold")]
                        else:
                            row[index] = [_word_ellipsis(line, widths[index]) for line in row[index]]
            if not headers or sum(widths) + 2 * (len(widths) - 1) <= self.width:
                break
        else:
            return None
        if piece.right_state and self.width is not None:
            widths[-1] += self.width - sum(widths) - 2 * (len(widths) - 1)
        starts = [sum(widths[:index]) + 2 * index for index in range(columns)]
        blocks = [_physical_rows(row) for row in rows]
        if headers:
            blocks.insert(0, [headers])
        edge = starts[-1] + widths[-1] if piece.right_state else None
        return [[_placed(row, starts, edge) for row in block] for block in blocks]

    def _draw_table(self, table: Table, console: Console) -> list[Text]:
        headers = [_text(header, _style.HEADER) for header in table.headers]
        for tight, bars in ((False, True), (True, True), (True, False)):
            blocks = [[line for row in block for line in _physical_rows([_cell_lines(cell, console, tight=tight, bars=bars) for cell in row])] for block in table.blocks]
            widths = _widths(headers, blocks)
            if self.width is None or sum(widths) + 3 * len(widths) + 1 <= self.width:
                return _bordered(headers, blocks, widths)
        return _stacked(headers, table.blocks, self.width, console)
