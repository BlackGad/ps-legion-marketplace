from io import StringIO
from typing import TextIO
from unicodedata import category

from rich.cells import cell_len, set_cell_size
from rich.console import Console
from rich.text import Text
from rich.theme import Theme

from legion.console import _style
from legion.console._cell import Cell
from legion.console._facts import Facts
from legion.console._lines import Lines
from legion.console._list_piece import ListPiece
from legion.console._problem import Problem
from legion.console._section import Section
from legion.console._table import Table
from legion.console._view import View

_TEXT_BREAKS = str.maketrans(dict.fromkeys("\t\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029", " "))
_THEME = Theme(_style.COLORS)
_STANDARD_THEME = Theme(_style.COLORS_16, inherit=False)


def _text(value: str, style: str = "") -> Text:
    value = value.replace("\r\n", "\n").translate(_TEXT_BREAKS)
    return Text("".join(char for char in value if category(char) not in {"Cc", "Cf"}), style=style)


def _cell_text(cell: Cell, *, tight: bool) -> Text:
    value = cell.short if tight and cell.short is not None else cell.text
    if tight and cell.role == "title" and cell_len(value) > 30:
        value = set_cell_size(value, 29).rstrip() + _style.ELLIPSIS
    return _text(value, "" if cell.role == "title" else cell.role or "")


def _widths(headers: list[Text], blocks: list[list[list[Text]]]) -> list[int]:
    return [max(cell_len(cell.plain) for cell in column) for column in zip(headers, *(row for block in blocks for row in block), strict=True)]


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
            label = _cell_text(row[0], tight=tight)
            if label.plain:
                lines.extend(label.wrap(console, width, overflow="fold"))
            for header, cell in zip(field_headers, row[1:], strict=True):
                value = _cell_text(cell, tight=tight)
                if not value.plain:
                    continue
                start = len(value.plain) - len(value.plain.lstrip())
                field = value[start:]
                if cell.group_message:
                    message_indent = indent if label.plain else ""
                    lines.extend(Text(message_indent).append(line) for line in field.wrap(console, width - len(message_indent), overflow="fold"))
                    continue
                lines.extend(_field_lines(header, field, label_width, indent, width, console))
    return lines


class Renderer:
    def __init__(self, *, width: int | None = None, color: bool = False) -> None:
        # Two columns can hold one wide glyph.
        self.width = max(2, width) if width is not None else None
        self.color = color

    def write(self, view: View, output: TextIO, *, screen: bool = False) -> None:
        console = self._console(output, screen=screen)
        lines = self._draw_view(view, console)
        if lines:
            console.print(Text("\n").join(lines), soft_wrap=True)

    def inline(self, cells: list[Cell]) -> str:
        output = StringIO()
        console = self._console(output, screen=True)
        text = Text().join(_cell_text(cell, tight=False) for cell in cells)
        console.print(Text("\n").join(self._wrap(text, console)), soft_wrap=True)
        return output.getvalue().removesuffix("\n")

    def choice_rows(self, piece: ListPiece, compact_columns: list[int]) -> list[str]:
        output = StringIO()
        console = self._console(output, screen=True)
        if piece.headers:
            lines = self._aligned_rows(piece)
            if lines is None:
                lines = self._compact_choices(piece, compact_columns)
        else:
            lines = [_cell_text(row[0], tight=False) for row in piece.rows]
        if self.width is not None:
            for line in lines:
                line.truncate(self.width, overflow="ellipsis")
        result = []
        for line in lines:
            console.print(line, soft_wrap=True)
            result.append(output.getvalue().removesuffix("\n"))
            output.seek(0)
            output.truncate()
        return result

    def _compact_choices(self, piece: ListPiece, columns: list[int]) -> list[Text]:
        assert self.width is not None
        first, title, last = columns
        headers = [_text(label, _style.HEADER) for label in piece.headers]
        rows = [headers, *[[_cell_text(cell, tight=True) for cell in row] for row in piece.rows]]
        widths = _widths(headers, [rows[1:]])
        middle = self.width - widths[first] - widths[last] - 4
        lines = []
        for row in rows:
            line = Text().append(row[first])
            if middle > 0:
                row[title].truncate(middle, overflow="ellipsis", pad=True)
                line.append(" " * (widths[first] - cell_len(row[first].plain) + 2)).append(row[title]).append("  ").append(row[last])
            elif self.width > widths[first] + 2:
                line.append("  ").append(row[title])
            lines.append(line)
        return lines

    def _console(self, output: TextIO, *, screen: bool) -> Console:
        console = Console(
            file=output,
            force_terminal=self.color,
            force_jupyter=False,
            color_system=("truecolor" if screen else "auto") if self.color else None,
            legacy_windows=None if self.color and not screen else False,
            theme=_THEME,
        )
        if console.color_system in {"standard", "windows"}:
            console.push_theme(_STANDARD_THEME)
        return console

    def _draw_view(self, view: View, console: Console) -> list[Text]:
        lines: list[Text] = []
        headings: list[Text] = []
        previous = None
        for piece in view.pieces:
            separated = isinstance(piece, (Section, Facts)) or (isinstance(piece, Problem) and isinstance(previous, Problem)) or (isinstance(piece, Lines) and isinstance(previous, ListPiece))
            if separated and lines and lines[-1].plain:
                lines.append(Text())
            if isinstance(piece, Section):
                title_lines = self._wrap(_text(piece.title, _style.SECTION), console)
                lines.extend(title_lines)
                headings.append(title_lines[-1])
            elif isinstance(piece, ListPiece):
                lines.extend(self._draw_list(piece, console))
            elif isinstance(piece, Lines):
                lines.extend(self._draw_lines(piece, console))
            elif isinstance(piece, Facts):
                labels = [_text(label, _style.HEADER) for label in piece.values]
                label_width = max((cell_len(label.plain) for label in labels), default=0)
                for label, value in zip(labels, piece.values.values(), strict=True):
                    lines.extend(_field_lines(label, _text(value), label_width, "", self.width, console))
            elif isinstance(piece, Problem):
                lines.extend(self._wrap(_text(piece.message, "danger"), console))
                lines.extend(self._wrap(_text("Fix: " + piece.fix), console))
            else:
                lines.extend(self._draw_table(piece, console))
            previous = piece
        if view.note:
            lines.extend(self._wrap(_text(view.note, _style.NOTE), console))
        for line in lines:
            line.rstrip()
        edge = self.width if self.width is not None else max((cell_len(line.plain) for line in lines), default=0)
        for heading in headings:
            available = edge - cell_len(heading.plain) - 1
            if available > 0:
                heading.append(" ").append(_style.RULE * available, _style.BORDER)
        return lines

    def _wrap(self, text: Text, console: Console) -> list[Text]:
        if self.width is None or cell_len(text.plain) <= self.width:
            return [text]
        spaces = len(text.plain) - len(text.plain.lstrip(" "))
        indent = " " * min(spaces, self.width // 2, self.width - 2)
        return [Text(indent).append(line) for line in text[spaces:].wrap(console, self.width - len(indent), overflow="fold")]

    def _draw_lines(self, piece: Lines, console: Console) -> list[Text]:
        if piece.lines:
            return [line for value in piece.lines for line in self._wrap(_cell_text(value, tight=False) if isinstance(value, Cell) else _text(value), console)]
        return self._wrap(_text(piece.empty, _style.NOTE), console) if piece.empty else []

    def _draw_list(self, piece: ListPiece, console: Console) -> list[Text]:
        if not piece.rows:
            return self._wrap(_text(piece.empty, _style.NOTE), console) if piece.empty else []
        if (aligned := self._aligned_rows(piece)) is not None:
            return aligned
        assert self.width is not None
        return _stacked([_text(header, _style.HEADER) for header in piece.headers], [[row] for row in piece.rows], self.width, console, tight=False)

    def _aligned_rows(self, piece: ListPiece) -> list[Text] | None:
        headers = [_text(header, _style.HEADER) for header in piece.headers]
        for tight in (False, True):
            rows = [[_cell_text(cell, tight=tight) for cell in row] for row in piece.rows]
            widths = _widths(headers, [rows])
            if self.width is None or sum(widths) + 2 * (len(widths) - 1) <= self.width:
                break
        else:
            return None
        lines = []
        for row in [headers, *rows]:
            line = Text()
            for cell, size in zip(row, widths, strict=True):
                line.append(cell).append(" " * (size - cell_len(cell.plain) + 2))
            line.rstrip()
            lines.append(line)
        return lines

    def _draw_table(self, table: Table, console: Console) -> list[Text]:
        headers = [_text(header, _style.HEADER) for header in table.headers]
        blocks = [[[_cell_text(cell, tight=False) for cell in row] for row in block] for block in table.blocks]
        widths = _widths(headers, blocks)
        if self.width is None or sum(widths) + 3 * len(widths) + 1 <= self.width:
            return _bordered(headers, blocks, widths)

        tight = [[[_cell_text(cell, tight=True) for cell in row] for row in block] for block in table.blocks]
        widths = _widths(headers, tight)
        if sum(widths) + 3 * len(widths) + 1 <= self.width:
            return _bordered(headers, tight, widths)
        return _stacked(headers, table.blocks, self.width, console)
