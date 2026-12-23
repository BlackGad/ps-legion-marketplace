from typing import TextIO
from unicodedata import category

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text
from rich.theme import Theme

from legion.console._cell import Cell
from legion.console._table import Table
from legion.console._view import View

_BORDER = "table.border"
_HEADER = "table.header"
_NOTE = "note"
_THEME = Theme({_BORDER: "grey70", _HEADER: "italic underline grey93", _NOTE: "grey70", "account": "pale_green3", "low": "yellow", "empty": "red"})
_STANDARD_THEME = Theme({_BORDER: "white", _HEADER: "italic underline bright_white", _NOTE: "white", "account": "green"}, inherit=False)


def _text(value: str, style: str = "") -> Text:
    return Text("".join(char for char in value if category(char) not in {"Cc", "Cf", "Zl", "Zp"}), style=style)


def _cell_text(cell: Cell, *, tight: bool) -> Text:
    value = cell.short if tight and cell.short is not None else cell.text
    return _text(value, cell.role or "")


def _widths(headers: list[Text], blocks: list[list[list[Text]]]) -> list[int]:
    return [max(cell_len(cell.plain) for cell in column) for column in zip(headers, *(row for block in blocks for row in block), strict=True)]


def _bordered(headers: list[Text], blocks: list[list[list[Text]]], widths: list[int]) -> list[Text]:
    rules = ["─" * (size + 2) for size in widths]
    lines = [Text("┌" + "┬".join(rules) + "┐", style=_BORDER)]
    for block in [[headers], *blocks]:
        if len(lines) > 1:
            lines.append(Text("├" + "┼".join(rules) + "┤", style=_BORDER))
        for row in block:
            line = Text().append("│", _BORDER)
            for cell, size in zip(row, widths, strict=True):
                line.append(" ").append(cell).append(" " * (size - cell_len(cell.plain) + 1)).append("│", _BORDER)
            lines.append(line)
    lines.append(Text("└" + "┴".join(rules) + "┘", style=_BORDER))
    return lines


def _stacked(headers: list[Text], blocks: list[list[list[Cell]]], width: int, console: Console) -> list[Text]:
    lines: list[Text] = []
    indent = "   " if width >= 12 else ""
    field_headers = headers[1:]
    label_width = max((cell_len(header.plain) for header in field_headers), default=0)
    for block in blocks:
        if lines:
            lines.append(Text())
        for row in block:
            label = _cell_text(row[0], tight=True)
            if label.plain:
                lines.extend(label.wrap(console, width, overflow="fold"))
            for header, cell in zip(field_headers, row[1:], strict=True):
                value = _cell_text(cell, tight=True)
                if not value.plain:
                    continue
                start = len(value.plain) - len(value.plain.lstrip())
                field = value[start:]
                if cell.group_message:
                    message_indent = indent if label.plain else ""
                    lines.extend(Text(message_indent).append(line) for line in field.wrap(console, width - len(message_indent), overflow="fold"))
                    continue
                padding = " " * (label_width - cell_len(header.plain) + 2)
                fact = Text(indent).append(header).append(padding).append(field)
                if cell_len(fact.plain) <= width:
                    lines.append(fact)
                else:
                    for part in [header, field]:
                        lines.extend(Text(indent).append(line) for line in part.wrap(console, width - len(indent), overflow="fold"))
    return lines


class Renderer:
    def __init__(self, *, width: int | None = None, color: bool = False) -> None:
        # Two columns can hold one wide glyph.
        self.width = max(2, width) if width is not None else None
        self.color = color

    def write(self, view: View, output: TextIO) -> None:
        console = Console(
            file=output,
            force_terminal=self.color,
            force_jupyter=False,
            color_system="auto" if self.color else None,
            legacy_windows=None if self.color else False,
            theme=_THEME,
        )
        if console.color_system in {"standard", "windows"}:
            console.push_theme(_STANDARD_THEME)
        lines = [line for piece in view.pieces for line in self._draw_table(piece, console)]
        if view.note:
            note = _text(view.note, _NOTE)
            lines.extend(note.wrap(console, self.width, overflow="fold") if self.width is not None else [note])
        if lines:
            console.print(Text("\n").join(lines), soft_wrap=True)

    def _draw_table(self, table: Table, console: Console) -> list[Text]:
        headers = [_text(header, _HEADER) for header in table.headers]
        blocks = [[[_cell_text(cell, tight=False) for cell in row] for row in block] for block in table.blocks]
        widths = _widths(headers, blocks)
        if self.width is None or sum(widths) + 3 * len(widths) + 1 <= self.width:
            return _bordered(headers, blocks, widths)

        tight = [[[_cell_text(cell, tight=True) for cell in row] for row in block] for block in table.blocks]
        widths = _widths(headers, tight)
        if sum(widths) + 3 * len(widths) + 1 <= self.width:
            return _bordered(headers, tight, widths)
        return _stacked(headers, table.blocks, self.width, console)
