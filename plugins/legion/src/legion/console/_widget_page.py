import webbrowser
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from functools import partial
from typing import Literal
from unicodedata import category, normalize

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.key_binding import KeyPressEvent
from prompt_toolkit.layout import (
    FormattedTextControl,
    HSplit,
    Layout,
    Window,
)
from prompt_toolkit.utils import get_cwidth
from rich.cells import cell_len, chop_cells, split_graphemes
from rich.text import Text

from legion.console import _style
from legion.console._box import Box
from legion.console._box_drawing import (
    boxes_per_row,
    grid_columns,
    padded,
    paint_box,
    right_aligned,
)
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.console._cell import Cell
from legion.console._lines import Lines
from legion.console._list_piece import ListPiece
from legion.console._page_entry import PageEntry
from legion.console._page_keys import PageKeys, page_renderer, run_page
from legion.console._page_reload import PageReload
from legion.console._renderer import Renderer
from legion.console._view import Gutter, Piece, View
from legion.console._widget_book import WidgetBook

_SPLIT_PREVIEW_WIDTH = 100


def _typed_text(text: str, event: KeyPressEvent, *, date_field: bool = False) -> str:
    if event.key_sequence[0].key == "c-h":
        return text[:-1]
    if "\x1b" in event.data:
        return text
    if date_field:
        typed = "".join(char for char in event.data if char in "0123456789-") if event.data.isprintable() else ""
        return text + typed[: 10 - len(text)]
    return text + "".join(" " if char.isspace() else char for char in event.data if char.isspace() or category(char) != "Cc")


def _offset(start: int, length: int, height: int, at: int | None = None) -> int:
    if at is not None:
        start = min(start, at) if at < start else max(start, at - height + 1)
    return max(0, min(start, length - height))


def _move[T](items: list[T], current: T, step: int) -> T:
    return items[max(0, min(items.index(current) + step, len(items) - 1))] if current in items else items[0]


def _sidebar_width(width: int) -> int:
    return min(19, width // 5) if width >= 80 else 0


def _panel_rows(view: View | None) -> list[BoxRow]:
    rows = []
    for piece in view.pieces if view else ():
        if isinstance(piece, ListPiece) and piece.opener:
            rows.append(piece.opener)
        elif isinstance(piece, Gutter):
            rows.extend(_panel_rows(piece.view))
    return rows


def _missing_notice(item: Box | BoxRow | None, path: tuple[str, ...] = ()) -> str:
    for key in path:
        if item:
            item = next((row for row in _panel_rows(item.detail) if row.id == key), item)
    if isinstance(item, BoxRow):
        label = item.label
    elif item:
        label = item.intro[0] if item.intro and item.intro[0].role == "strong" else item.title
    else:
        label = Cell()
    name = Renderer(color=False).screen_cell(label).plain.strip()
    return f'"{name}" is no longer shown.' if name else "The item is no longer shown."


def _behind_panel(line: Text) -> Text:
    # Leave room for the hidden pointer so the covered board keeps its alignment.
    if marker := next((span for span in line.spans if span.style == _style.POINTER_ROLE), None):
        line = line[: marker.start].append(" " * (marker.end - marker.start)).append(line[marker.end :])
    line.stylize("dim")
    return line


def _screen_line(line: Text) -> Text:
    # Prompt Toolkit counts code points. A joined emoji can occupy fewer cells on the terminal.
    text = line.plain
    start = index = 0
    result = Text()
    for glyph in chop_cells(text, 1):
        end = index + len(glyph)
        width = cell_len(glyph)
        if get_cwidth(glyph) != width:
            result.append(line[start:index]).append("?" * width)
            start = end
        index = end
    return result.append(line[start:]) if start else line


def _search_tail(query: str, width: int) -> str:
    glyphs, cells = split_graphemes(query)
    for start, _, size in glyphs:
        if cells < width:
            return "/" + query[start:]
        cells -= size
    return "/"


class WidgetPage:
    def __init__(
        self, book: WidgetBook, load: Callable[[str], WidgetBook], *, color: bool, interval: float = 2, browse: Callable[[str], str] | None = None, pin: Callable[[str, bool], str] | None = None
    ) -> None:
        self.book = book
        self.load = load
        self.browse = browse
        self.pin = pin
        self.color = color
        self.entry = self.nav = book.entries[0].id
        self.focus: Literal["list", "box", "row"] = "list"
        self.box = self.row = ""
        self.opener: Box | BoxRow | None = None
        self.popup = False
        self.panel_path: list[str] = []
        self.panel_row = ""
        self.filter = "all"
        self.range_selected = False
        self.date_range = ("", "")
        self.range_input: list[str] = []
        self.preview_actions = False
        self.offset = self.nav_offset = self.panel_offset = 0
        self.follow = True
        self.notice = ""
        self.query = ""
        self.searching = False
        self.view = self.unfiltered_view = book.view(self.entry)
        self.reading = PageReload(partial(load, ""), self._publish, interval, initial=True)

    def show(self) -> None:
        keys = PageKeys()
        keys.bind(["up", "down", "left", "right"], "Move", self._arrow, hint=False)
        keys.bind(["pageup", "pagedown"], "Scroll", self._page, hint=False)
        keys.bind("enter", "Open", self._open, hint=False)
        keys.bind("escape", "Back", self._back, eager=True, hint=False)
        keys.bind("/", "Search", self._search, hint=False)
        keys.bindings.add("<any>", filter=Condition(lambda: self.searching))(self._type_search)
        keys.bindings.add("backspace", filter=Condition(lambda: self.searching))(self._type_search)
        editing_range = Condition(lambda: bool(self.range_input))
        keys.bindings.add("<any>", filter=editing_range)(self._type_date)
        keys.bindings.add("backspace", filter=editing_range)(self._type_date)
        if self.pin:
            keys.bind("p", "Pin", self._toggle_pin, hint=False)
        keys.cancel()

        def hints() -> list[Cell]:
            if not self.reading.attempted:
                text = "[Esc] Back"
            elif self.range_input:
                text = "[Enter] Keep date  [Esc] Cancel"
            elif self.range_selected:
                text = "[←→] Filter  [Enter] Set dates  [↑↓] Choose rows"
            elif (box := self._box()) and box.is_list and self._list_has_focus(get_app().output.get_size().columns):
                escape = "Close" if self.opener else "Clear" if self.query else "Back"
                text = f"[↑↓] Choose  [Enter] Show  [Esc] {escape}"
                if box.filters:
                    text += "  [←→] Filter"
            elif self.opener:
                escape = "Back" if self.panel_path else "Close"
                if _panel_rows(self._details()):
                    text = f"[Enter] Open  [↑↓] Move  [PgUp/PgDn] Scroll  [Esc] {escape}"
                else:
                    text = f"[↑↓] Move  [Esc] {escape}"
                    if self._link():
                        text = "[Enter] Open link  " + text
            else:
                escape = "Close" if self.popup else "Clear" if self.query else "Back"
                enter = "Close" if self.popup else "Open"
                prefix = "[↑↓←→] Move  " if get_app().output.get_size().columns >= 40 else ""
                text = "[Enter/Esc] Close" if self.popup and not prefix else f"{prefix}[Enter] {enter}  [Esc] {escape}"
            if self._pin_row():
                text += "  [P] Pin"
            if self.searching:
                text = "[Enter] Keep  [Esc] Clear"
            elif (box := self._box()) and box.searchable and (not self.opener or get_app().output.get_size().columns >= _SPLIT_PREVIEW_WIDTH):
                text += "  [/] Search"
            return [Cell(text, role="hint"), Cell()]

        keys.hints.append(hints)
        body = Window(FormattedTextControl(self._screen, focusable=True), always_hide_cursor=True, wrap_lines=False)

        def start(app: Application[None]) -> None:
            app.after_render -= start
            app.key_processor.before_key_press += lambda _: self._clear_notice()
            self.reading.watch(app)

        run_page(Layout(HSplit([body, keys.window(self.color)]), focused_element=body), keys, color=self.color, after_render=start)

    def _clear_notice(self) -> None:
        self.notice = ""

    def _search(self, event: KeyPressEvent) -> None:
        if self.searching:
            self._type_search(event)
        elif (box := self._box()) and box.searchable and (not self.opener or event.app.output.get_size().columns >= _SPLIT_PREVIEW_WIDTH):
            self.searching = True

    def _type_search(self, event: KeyPressEvent) -> None:
        self.query = _typed_text(self.query, event)
        self._search_changed()

    def _apply_search(self) -> None:
        self.view = self.unfiltered_view
        words = normalize("NFC", self.query.lower()).split()
        if any(box.is_list for box in self._boxes()):
            pieces = []
            for piece in self.view.pieces:
                if isinstance(piece, BoxGrid) and (box := piece.columns[0][0]).is_list:
                    if box.id == "artifacts" and self.filter == "pinned":
                        self._check_pin_filter(box, words)
                    chosen = "custom" if self.range_selected else self.filter
                    labels = [entry.label if entry.count is None else f"{entry.label} {entry.count}" for entry in box.filters]
                    filters = [f"[{label}]" if entry.id == chosen else label for entry, label in zip(box.filters, labels, strict=True)]
                    start, end = self.date_range
                    rows = [row for row in box.rows if not box.filters or not row.id or self.filter in (row.list_tags or row.tags) or (self.filter == "custom" and start <= row.day <= end)]
                    badge = Cell(str(sum(bool(row.id) for row in rows)), role="muted") if box.id == "history" and box.badge.text else box.badge
                    if words and box.searchable:
                        rows = [row for row in rows if not row.id or self._matches(row, words)]
                    empty = "Nothing found." if words and box.searchable else "No matching items"
                    column = [replace(box, rows=rows or [BoxRow(Cell(empty, role="muted"))], badge=badge), *piece.columns[0][1:]]
                    dates = self.range_input or list(self.date_range)
                    header = [Cell("   ".join(filters), role="muted")] if filters else []
                    if self.range_input or self.filter == "custom":
                        fields = [f"{label} {value}" for label, value in zip(("From", "To"), dates, strict=False)]
                        if self.range_input:
                            fields[-1] = "[" + fields[-1] + "▏]"
                        header.append(Cell("    ".join(fields), role="muted"))
                    if header:
                        pieces.append(Lines(header))
                    pieces.append(BoxGrid([column]))
                else:
                    pieces.append(piece)
            self.view = replace(self.view, pieces=pieces)

    def _check_pin_filter(self, box: Box, words: list[str]) -> None:
        opened = next((row for row in box.rows if self.opener and row.id == self.opener.id), None)
        if opened and "pinned" not in opened.list_tags:
            self._close_details()
        if len(box.filters) == 1 and not (self.view.read_failed or self.view.failed_openers):
            self.filter = "all"
        elif any(row.id == self.row and "pinned" not in row.list_tags for row in box.rows):
            self.row = next((row.id for row in box.rows if "pinned" in row.list_tags and self._matches(row, words)), "")
            self.focus = "row" if self.row else "box"

    def _matches(self, row: BoxRow, words: list[str]) -> bool:
        return (self.opener is not None and row.id == self.opener.id) or all(
            any(tag.startswith(word[1:]) for tag in row.tags) if row.list_tags and word.startswith("#") else word in row.search_text for word in words
        )

    def _search_changed(self) -> None:
        self._apply_search()
        if self.focus in {"box", "row"} and self._row() is None:
            self._focus_box(self.box, row=0)
        self.offset = 0
        self.follow = True

    def _close_details(self) -> None:
        self.opener = None
        self.panel_path.clear()
        self.panel_row = ""
        self.preview_actions = False

    def _boxes(self, view: View | None = None) -> list[Box]:
        return [box for piece in (view or self.view).pieces if isinstance(piece, BoxGrid) for column in piece.columns for box in column]

    def _box(self) -> Box | None:
        return next((box for box in self._boxes() if box.id == self.box), None)

    def _rows(self) -> list[BoxRow]:
        box = self._box()
        return [row for row in [*box.rows, box.footer] if row and row.id] if box else []

    def _row(self) -> BoxRow | None:
        return next((row for row in self._rows() if row.id == self.row), None)

    def _pin_row(self) -> BoxRow | None:
        if self.pin and self.box == "artifacts":
            return self.opener if isinstance(self.opener, BoxRow) else self._row() if self.focus == "row" else None
        return None

    def _toggle_pin(self, event: KeyPressEvent) -> None:
        if self.searching:
            self._type_search(event)
        elif self.pin and (row := self._pin_row()):
            self.notice = self.pin(row.id, not row.mark.text.strip())
            if not self.notice:
                self.reading.request()

    def _panel(self) -> tuple[View | None, str]:
        if self.opener is None:
            return None, ""
        detail, context = self.opener.detail, self.opener.context
        for key in self.panel_path:
            child = next((child for child in _panel_rows(detail) if child.id == key), None)
            if child is None:
                return None, ""
            if child.inline and detail and child.detail:
                label = Cell("▸ ", parts=[child.label])
                pieces = [replace(piece, rows=[[label, child.value]]) if isinstance(piece, ListPiece) and piece.opener is child else piece for piece in detail.pieces]
                return replace(detail, pieces=pieces, inline_detail=(child.label, child.detail)), child.context
            detail = child.detail
            context = child.context or context
        return detail, context

    def _details(self) -> View | None:
        return self._panel()[0]

    def _link(self) -> str:
        row = self._row()
        return row.link if row else ""

    def _open_link(self) -> None:
        try:
            opened = webbrowser.open(self._link())
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            self.notice = "Could not open the link."

    def _entry(self) -> PageEntry | None:
        return next((entry for entry in self.book.entries if entry.id == self.entry), None)

    def _entries(self) -> list[PageEntry]:
        selected = self._entry()
        project = (selected.parent or selected.id) if selected else ""
        return [entry for entry in self.book.entries if not entry.parent or entry.parent == project]

    def _context(self) -> str:
        entry = self._entry()
        context = self._panel()[1]
        return context or (entry.context if entry else "")

    def _refresh(self, *, immediate: bool = True) -> None:
        context = self._context()
        self.reading.load = partial(self.load, context)
        if immediate and context != self.book.context:
            self.reading.request()

    def _locate_panel(self, identity: str, *, unfiltered: bool = False) -> Box | BoxRow | None:
        view = self.unfiltered_view if unfiltered else self.view
        for candidate in sorted(self._boxes(view), key=lambda item: item.id != self.box):
            openers = [item for item in (*candidate.rows, candidate.footer, candidate) if item is not None and item.detail is not None]
            for opener in sorted(openers, key=lambda item: item.id != identity):
                # Goal and milestone details list their tasks directly.
                found = opener if opener.id == identity else next((row for row in _panel_rows(opener.detail) if row.id == identity), None)
                if found is None:
                    continue
                if unfiltered:
                    return found
                if isinstance(opener, BoxRow):
                    self.box, self.row, self.focus = candidate.id, opener.id, "row"
                elif candidate.id != self.box or found is not opener:
                    self._focus_box(candidate.id)
                return found
        return None

    def _publish(self, book: WidgetBook) -> None:
        wanted = self._context()
        if book.context != wanted:
            self._refresh()
            return
        ids = [entry.id for entry in book.entries if entry.id]
        self.book = book
        if self.nav not in ids:
            self.nav = book.entries[0].id
        if self.entry not in ids:
            self._choose(book.entries[0].id)
            self.notice = "The entry is no longer shown."
            return
        previous_row = self._row() if self.opener is None else None
        self.unfiltered_view = book.view(self.entry)
        self._apply_search()
        if self.opener is None and self.focus != "list" and self._box() is None:
            self._locate_panel(self.row or self.box)
        box = self._box()
        self.popup = self.popup and bool(box and box.popup_accounts)
        if self.opener and not (self.view.read_failed or self.opener.id in self.view.failed_openers or (box and box.read_failed)):
            previous = self.opener
            identity = previous.id
            self.opener = self._locate_panel(identity)
            if self.opener is None and box and box.id == "history":
                self.opener = self._locate_panel(identity, unfiltered=True)
            if self._details() is None:
                old_path = self.panel_path[:]
                while self.panel_path and self._details() is None:
                    self.panel_path.pop()
                if self._details() is None:
                    self._close_details()
                    old_path.clear()
                self.panel_row = ""
                self.preview_actions = False
                self.panel_offset = 0
                self.notice = _missing_notice(previous, tuple(old_path[: len(self.panel_path) + 1]))
        if (self.box and self._box() is None) or (self.row and self._row() is None):
            if self.row and previous_row:
                self.notice = _missing_notice(previous_row)
            if self._box() is None:
                self.box = next((box.id for box in self._boxes()), "")
            self.row = ""
            if self.focus == "row":
                self.focus = "box"
            self.follow = True
        if box and box.is_list and self.focus == "box" and not self.opener:
            self._focus_box(box.id, row=0)
        self._refresh(immediate=False)

    def _choose(self, identity: str) -> None:
        self.entry = self.nav = identity
        self.query = ""
        self.searching = False
        self.range_selected = False
        self.range_input = []
        self.date_range = ("", "")
        self.view = self.unfiltered_view = self.book.view(identity)
        self.box = next((box.id for box in self._boxes()), "")
        box = self._box()
        self.filter = box.default_filter if box else "all"
        self._apply_search()
        self.row = self.notice = ""
        self._close_details()
        self.popup = False
        self.offset = self.panel_offset = 0
        self.focus = "box" if self.box else "list"
        if (box := self._box()) and box.is_list:
            self._focus_box(box.id, row=0)
        self.follow = True
        self._refresh()

    def _focus_box(self, box: str, *, row: int | None = None) -> None:
        self.box, self.row, self.focus = box, "", "box"
        if row is not None and (rows := self._rows()):
            self.row, self.focus = rows[row].id, "row"

    def _sideways(self, width: int, step: int) -> None:
        box = self._box()
        if box is None:
            return
        side = _sidebar_width(width)
        content = width - (side + 2 if side else 0)
        for piece in self.view.pieces:
            if isinstance(piece, BoxGrid):
                columns = grid_columns(piece, content, width)
                if len(columns) == 1 and box.timeline and box in columns[0]:
                    ids = [row.id for row in self._rows()]
                    row = _move(ids, self.row, step)
                    if row != self.row or step > 0:
                        self.row = row
                        return
                for index, column in enumerate(columns):
                    if box in column and 0 <= index + step < len(columns):
                        choices = columns[index + step]
                        if choices:
                            neighbour = choices[min(column.index(box), len(choices) - 1)]
                            self._focus_box(neighbour.id, row=0)
                        return
        if step < 0:
            self._focus_box(self.box)

    def _move_row(self, step: int) -> None:
        rows = [row.id for row in self._rows()]
        if rows and (row := _move(rows, self.row, step)) != self.row:
            self.row, self.focus = row, "row"
            return
        boxes = [box.id for box in self._boxes()]
        if (box := _move(boxes, self.box, step)) != self.box:
            self._focus_box(box, row=0 if step > 0 else -1)

    def _list_has_focus(self, width: int) -> bool:
        return self.focus != "list" and not self.preview_actions and (not self.opener or width >= _SPLIT_PREVIEW_WIDTH)

    def _list_arrow(self, box: Box, key: str) -> None:
        if self.range_input:
            return
        if key in ("left", "right"):
            if not box.filters:
                return
            current = "custom" if self.range_selected else self.filter
            choice = _move([entry.id for entry in box.filters], current, -1 if key == "left" else 1)
            self.range_selected = choice == "custom"
            self._set_filter(box, self.filter if self.range_selected else choice)
        else:
            if self.range_selected:
                self.range_selected = False
                self._apply_search()
            before = self.row
            self._move_row(-1 if key == "up" else 1)
            if self.opener and self.row != before:
                self.opener = self._row()
                self.panel_path.clear()
                self.panel_row = ""
                self.panel_offset = 0
                self._refresh()
        self.follow = True

    def _set_filter(self, box: Box, choice: str) -> None:
        self.filter = choice
        self._apply_search()
        if self._row() is None or (isinstance(self.opener, BoxRow) and self.opener.id not in {row.id for row in self._rows()}):
            self._close_details()
            self._focus_box(box.id, row=0)
            self._refresh()

    def _type_date(self, event: KeyPressEvent) -> None:
        self.range_input[-1] = _typed_text(self.range_input[-1], event, date_field=True)
        self._apply_search()

    def _arrow(self, event: KeyPressEvent) -> None:
        self.popup = False
        key = event.key_sequence[0].key
        step = -1 if key == "up" else 1
        if (box := self._box()) and box.is_list and self._list_has_focus(event.app.output.get_size().columns):
            self._list_arrow(box, key)
            return
        if self.opener:
            if key in ("up", "down"):
                if rows := _panel_rows(self._details()):
                    keys = [row.id for row in rows]
                    self.panel_row = (keys[0] if step > 0 else keys[-1]) if not self.panel_row else _move(keys, self.panel_row, step)
                else:
                    self.panel_offset += step
            return
        self.follow = True
        if self.focus == "list":
            if key == "right":
                if boxes := self._boxes():
                    self.box = self.box or boxes[0].id
                    self.focus = "box"
            elif key in ("up", "down"):
                ids = [entry.id for entry in self._entries() if entry.id]
                self.nav = _move(ids, self.nav, step)
        elif self.focus == "box":
            self._box_arrow(key, event.app.output.get_size().columns)
        elif key in ("left", "right"):
            self._sideways(event.app.output.get_size().columns, -1 if key == "left" else 1)
        else:
            self._move_row(step)

    def _box_arrow(self, key: str, width: int) -> None:
        if (box := self._box()) and box.popup_accounts:
            grid = self._popup_grid(box)
            boxes = grid.columns[0]
            side = _sidebar_width(width)
            count = boxes_per_row(grid, width - (side + 2 if side else 0))
            current = boxes.index(box)
            index = current + {"left": -1, "right": 1, "up": -count, "down": count}[key]
            if key == "down" and current // count < (len(boxes) - 1) // count:
                index = min(index, len(boxes) - 1)
            if 0 <= index < len(boxes):
                self._focus_box(boxes[index].id)
                return
            if key in ("up", "down"):
                self.box = (boxes[0] if key == "up" else boxes[-1]).id
        if key == "left":
            self.focus = "list"
        elif key == "right":
            if rows := self._rows():
                self.row, self.focus = rows[0].id, "row"
        elif boxes := [item.id for item in self._boxes()]:
            self.box = _move(boxes, self.box, -1 if key == "up" else 1)

    def _page(self, event: KeyPressEvent) -> None:
        if self.popup:
            return
        distance = max(1, event.app.output.get_size().rows - 5)
        step = -distance if event.key_sequence[0].key == "pageup" else distance
        if self.opener:
            self.panel_row = ""
            self.panel_offset += step
        elif self.focus == "list":
            entries = [entry.id for entry in self._entries() if entry.id]
            self.nav = entries[max(0, min(entries.index(self.nav) + step, len(entries) - 1))]
            self.follow = True
        else:
            self.offset += step
            self.follow = False

    def _advance_range(self, box: Box) -> None:
        if not self.range_input:
            self.range_input = [self.date_range[0]]
        else:
            value = self.range_input[-1]
            try:
                if date.fromisoformat(value).isoformat() != value:
                    return
            except ValueError:
                return
            if len(self.range_input) == 1:
                self.range_input.append(self.date_range[1])
            else:
                first, last = sorted(self.range_input)
                self.date_range = first, last
                self.range_input = []
                self.range_selected = False
                self._set_filter(box, "custom")
        self._apply_search()

    def _open(self, event: KeyPressEvent) -> None:
        if self.range_selected and (box := self._box()):
            self._advance_range(box)
            return
        if self.searching:
            self.searching = False
            return
        if self.opener:
            if (box := self._box()) and box.is_list and not self.preview_actions and (self._list_has_focus(event.app.output.get_size().columns) or not self.panel_row):
                self.preview_actions = True
                rows = _panel_rows(self._details())
                self.panel_row = rows[0].id if rows else ""
                return
            child = next((row for row in _panel_rows(self._details()) if row.id == self.panel_row), None) if self.panel_row else None
            if child and child.target:
                self._choose(child.target)
                self.opener = self._locate_panel(child.id)
                self._refresh()
            elif child and child.context and child.detail is None and self.browse:
                if child.inline:
                    self.panel_path.clear()
                    self.panel_offset = 0
                    self._refresh()
                self.notice = self.browse(child.context)
            elif child:
                if child.inline:
                    self.panel_path[:] = [child.id]
                else:
                    self.panel_path.append(child.id)
                    self.panel_row = ""
                self.panel_offset = 0
                self._refresh()
            elif self._link():
                self._open_link()
            return
        self._open_selection()

    def _open_selection(self) -> None:
        if self.focus == "list":
            self._choose(self.nav)
        elif target := (row.target if (row := self._row()) else box.target if (box := self._box()) else ""):
            self._choose(target)
        elif (box := self._box()) and box.popup_accounts:
            self.popup = not self.popup
            self.follow = True
        elif opener := row if row and row.detail is not None else self._box():
            if opener.detail is None:
                return
            self.opener = opener
            self.panel_offset = 0
            self.notice = ""
            self._refresh()

    def _back(self, event: KeyPressEvent) -> None:
        if self.popup:
            self.popup = False
        elif self.range_input or self.range_selected:
            self.range_input = []
            self.range_selected = False
            self._apply_search()
        elif self.searching:
            self.query = ""
            self.searching = False
            self._search_changed()
        elif self.opener:
            if self.panel_path:
                self.panel_row = self.panel_path.pop()
                self.panel_offset = 0
            elif self.preview_actions and _panel_rows(self._details()) and event.app.output.get_size().columns >= _SPLIT_PREVIEW_WIDTH:
                self.preview_actions = False
                self.panel_row = ""
            else:
                self._close_details()
                if self.query:
                    self._search_changed()
            self._refresh()
        elif self.searching or self.query:
            self.query = ""
            self.searching = False
            self._search_changed()
        elif self.entry != self.book.entries[0].id:
            entry = self._entry()
            self._choose(entry.parent if entry and entry.parent else self.book.entries[0].id)
            self.focus = "list"
        else:
            event.app.exit()

    def _sidebar(self, width: int, height: int) -> list[Text]:
        renderer = page_renderer(width, self.color)
        entries = self._entries()
        rows = []
        chosen = self.nav if self.focus == "list" else self.entry
        for entry in entries:
            label, badge = renderer.screen_cell(entry.label), renderer.screen_cell(entry.badge)
            pointer = self.focus == "list" and entry.id == chosen and not self.opener
            prefix = Text().append(_style.POINTER, _style.POINTER_ROLE) if pointer else Text("  ")
            badge_room = badge.cell_len + 1 if badge.plain else 0
            if entry.compact_label is not None and prefix.cell_len + label.cell_len + badge_room > width - 1:
                label = renderer.screen_cell(entry.compact_label)
            picked = entry.id == self.entry
            if picked:
                label.stylize("hint")
            line = padded(right_aligned(prefix.append(label), badge, width - 1), width)
            if picked:
                line.stylize("selected")
            rows.append(line)
        at = next((index for index, entry in enumerate(entries) if entry.id == chosen), 0)
        self.nav_offset = _offset(self.nav_offset, len(rows), height, at)
        return rows[self.nav_offset : self.nav_offset + height]

    def _paint_popup(self, lines: list[Text], box: Box, anchor: int, width: int, height: int) -> None:
        marker = next(span for span in lines[anchor].spans if span.style == _style.POINTER_ROLE)
        left = max(0, cell_len(lines[anchor].plain[: marker.start]) - 3)  # The frame starts with "╭─ ".
        width = min(self._popup_grid(box).box_width, width - left)
        renderer = page_renderer(width, self.color, selected=box.id)

        def draw(rows: list[BoxRow]) -> list[Text]:
            return renderer.screen_lines(View([BoxGrid([[replace(box, rows=rows)]])]))

        title, _, *windows = box.rows
        if width == 36:
            windows = [
                replace(row, label=Cell("  ", parts=[replace(row.label, text=row.label.text.ljust(8)), row.value]), value=Cell(), notes=[Cell(" " * 10, parts=[note]) for note in row.notes])
                if row.value.text or row.value.parts
                else row
                for row in windows
            ]
        accounts = box.popup_accounts
        room = max(1, height - len(draw([title, *windows])))
        if len(accounts) > room:
            accounts = [*accounts[: room - 1], BoxRow(Cell(f"  and {len(accounts) - room + 1} more", role="muted"))]
        popup = draw([title, *accounts, *windows])
        if width >= 8:
            # A blank line separates this row of boxes from the next row or widget.
            end = next((index for index in range(anchor + 1, len(lines)) if not lines[index].plain), len(lines))
            padding = Text("│" + " " * (width - 2) + "│")
            popup[-1:-1] = [padding.copy() for _ in range(end - anchor - len(popup))]
            popup[0].stylize("hint")
            popup[-1].stylize("hint")
            for line in popup[1:-1]:
                line.stylize("hint", 0, 1)
                line.stylize("hint", len(line) - 1)
        if len(popup) > height:
            popup = [*popup[: height - 1], popup[-1]] if height >= 4 else popup[1 : height + 1]
        paint_box(lines, popup, min(anchor, height - len(popup)), left, width)

    def _popup_grid(self, box: Box) -> BoxGrid:
        return next(piece for piece in self.view.pieces if isinstance(piece, BoxGrid) and box in piece.columns[0])

    def _screen(self) -> ANSI:
        size = get_app().output.get_size()
        width, height = size.columns, max(1, size.rows - (2 if size.rows >= 8 else 1))
        renderer = page_renderer(width, self.color)
        if not self.reading.attempted:
            return ANSI(renderer.inline([Cell("Loading…", role="muted")]))
        side = _sidebar_width(width)
        wide = bool(side)
        sidebar_height = height - 2 if wide else max(1, min(5, height // 3))
        sidebar = self._sidebar(side if wide else width, sidebar_height)
        if wide:
            sidebar = [Text(" Legion", "section"), Text(), *sidebar]
        else:
            sidebar.append(Text(_style.RULE * width, _style.BORDER))
            height = max(1, height - len(sidebar))
        detail = self._details()
        split_list = bool((box := self._box()) and box.is_list and detail is not None)
        content = width - (side + 2 if wide else 0)
        panel = (min(content - 43, content * 57 // 100) if split_list else width * 2 // 5) if detail is not None and width >= _SPLIT_PREVIEW_WIDTH else 0
        selected = self.box if self.focus == "box" else f"{self.box}/{self.row}" if self.focus == "row" else ""
        board = page_renderer(content - panel if split_list else content, self.color, selected=selected, layout_width=width)
        notices = [Cell(text, role="danger") for text in ("Read failed." if self.reading.failed else "", self.notice) if text]
        if self.searching or self.query:
            notices.append(Cell(_search_tail(self.query, content), role="hint"))
        view = self.view
        header: list[Piece] = [Lines(notices)]
        if split_list and panel:
            header.extend(view.pieces[:-1])
            view = replace(view, pieces=view.pieces[-1:])
        fixed = (page_renderer(content, self.color) if split_list and panel else board).screen_lines(View(header))[:height]
        height -= len(fixed)
        main = board.screen_lines(view)
        at = next((index for index, line in enumerate(main) if any(span.style == _style.POINTER_ROLE for span in line.spans)), None)
        if detail is None or split_list:
            self.offset = _offset(self.offset, len(main), height, at if self.follow else None)
        main = main[self.offset : self.offset + height]
        if self.popup and box and at is not None and 0 <= at - self.offset < height:
            self._paint_popup(main, box, at - self.offset, content, height)
        panel_lines = []
        if detail is not None:
            panel_lines = page_renderer((panel or content) - 2, self.color, selected=self.panel_row).screen_lines(detail)
            at = next((index for index, line in enumerate(panel_lines) if any(span.style == _style.POINTER_ROLE for span in line.spans)), None)
            self.panel_offset = _offset(self.panel_offset, len(panel_lines), height, at)
            panel_lines = panel_lines[self.panel_offset : self.panel_offset + height]
            if not panel:
                main = panel_lines
        if not wide:
            return ANSI(renderer.screen_text([_screen_line(line) for line in [*sidebar, *fixed, *main]]))
        lines = []
        for index in range(height + len(fixed)):
            nav = sidebar[index] if index < len(sidebar) else Text()
            line = padded(nav, side).append("│ ", _style.BORDER)
            row = index - len(fixed)
            board_line = main[row] if 0 <= row < len(main) else Text()
            if row < 0:
                line.append(fixed[index])
            elif panel:
                visible = content - panel
                board_line.truncate(visible, overflow="crop", pad=True)
                if split_list:
                    line.append(board_line).append("  ")
                else:
                    line.append(_behind_panel(board_line)).append("┃ ", "hint")
                if row < len(panel_lines):
                    line.append(panel_lines[row])
            else:
                line.append(padded(board_line, content))
            lines.append(line)
        return ANSI(renderer.screen_text([_screen_line(line) for line in lines]))
