from collections.abc import Callable
from functools import partial
from typing import Literal

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.key_binding import KeyPressEvent
from prompt_toolkit.layout import FormattedTextControl, HSplit, Layout, Window
from rich.text import Text

from legion.console import _style
from legion.console._box import Box
from legion.console._box_drawing import fitted, padded
from legion.console._box_grid import BoxGrid
from legion.console._box_row import BoxRow
from legion.console._cell import Cell
from legion.console._lines import Lines
from legion.console._page_entry import PageEntry
from legion.console._page_keys import PageKeys, page_renderer, run_page
from legion.console._page_reload import PageReload
from legion.console._view import View
from legion.console._widget_book import WidgetBook


def _offset(start: int, length: int, height: int, at: int | None = None) -> int:
    if at is not None:
        start = min(start, at) if at < start else max(start, at - height + 1)
    return max(0, min(start, length - height))


def _move[T](items: list[T], current: T, step: int) -> T:
    return items[max(0, min(items.index(current) + step, len(items) - 1))] if current in items else items[0]


class WidgetPage:
    def __init__(self, book: WidgetBook, load: Callable[[str], WidgetBook], *, color: bool, interval: float = 2) -> None:
        self.book = book
        self.load = load
        self.color = color
        self.entry = self.nav = book.entries[0].id
        self.focus: Literal["list", "box", "row"] = "list"
        self.box = self.row = ""
        self.opened = False
        self.offset = self.nav_offset = self.panel_offset = 0
        self.follow = True
        self.notice = ""
        self.view = book.view(self.entry)
        self.reading = PageReload(partial(load, ""), self._publish, interval, initial=True)

    def show(self) -> None:
        keys = PageKeys()
        keys.bind(["up", "down", "left", "right"], "Move", self._arrow, hint=False)
        keys.bind(["pageup", "pagedown"], "Scroll", self._page, hint=False)
        keys.bind("enter", "Open", self._open, hint=False)
        keys.bind("escape", "Back", self._back, eager=True, hint=False)
        keys.cancel()
        keys.hints.append(lambda: [Cell("[↑↓] Move  [Esc] Close" if self.opened else "[↑↓←→] Move  [Enter] Open  [Esc] Back", role="hint"), Cell()])
        body = Window(FormattedTextControl(self._screen, focusable=True), always_hide_cursor=True, wrap_lines=False)

        def start(app: Application[None]) -> None:
            app.after_render -= start
            self.reading.watch(app)

        run_page(Layout(HSplit([body, keys.window(self.color)]), focused_element=body), keys, color=self.color, after_render=start)

    def _entries(self, width: int) -> list[PageEntry]:
        return [entry for entry in self.book.entries if width >= 80 or not entry.quiet or entry.id in (self.entry, self.nav)]

    def _boxes(self) -> list[Box]:
        return [box for piece in self.view.pieces if isinstance(piece, BoxGrid) for column in piece.columns for box in column]

    def _box(self) -> Box | None:
        return next((box for box in self._boxes() if box.id == self.box), None)

    def _rows(self) -> list[BoxRow]:
        box = self._box()
        return [row for row in box.rows if row.id] if box else []

    def _row(self) -> BoxRow | None:
        return next((row for row in self._rows() if row.id == self.row), None)

    def _details(self) -> View | None:
        box, row = self._box(), self._row()
        return (row.detail if row else None) or (box.detail if box else None)

    def _context(self) -> str:
        entry = next((entry for entry in self.book.entries if entry.id == self.entry), None)
        row = self._row() if self.opened else None
        return (row.context if row else "") or (entry.context if entry else "")

    def _refresh(self) -> None:
        context = self._context()
        self.reading.load = partial(self.load, context)
        if context != self.book.context:
            self.reading.request()

    def _publish(self, book: WidgetBook) -> None:
        self.book = book
        ids = [entry.id for entry in book.entries if entry.id]
        if self.nav not in ids:
            self.nav = book.entries[0].id
        if self.entry not in ids:
            self._choose(book.entries[0].id)
            self.notice = "The entry is gone."
            return
        self.view = book.view(self.entry)
        if (self.box and self._box() is None) or (self.row and self._row() is None):
            self.notice = "The item is gone."
            self.opened = False
            if self._box() is None:
                self.box = next((box.id for box in self._boxes()), "")
            self.row = ""
            if self.focus == "row":
                self.focus = "box"
            self.follow = True
        self._refresh()

    def _choose(self, identity: str) -> None:
        self.entry = self.nav = identity
        self.view = self.book.view(identity)
        self.box = next((box.id for box in self._boxes()), "")
        self.row = self.notice = ""
        self.opened = False
        self.offset = self.panel_offset = 0
        self.focus = "box" if self.box else "list"
        self.follow = True
        self._refresh()

    def _arrow(self, event: KeyPressEvent) -> None:
        key = event.key_sequence[0].key
        step = -1 if key == "up" else 1
        if self.opened:
            if key in ("up", "down"):
                self.panel_offset += step
            return
        self.follow = True
        if self.focus == "list":
            if key == "right":
                if boxes := self._boxes():
                    self.box = self.box or boxes[0].id
                    self.focus = "box"
            elif key in ("up", "down"):
                ids = [entry.id for entry in self._entries(event.app.output.get_size().columns) if entry.id]
                self.nav = _move(ids, self.nav, step)
        elif self.focus == "box":
            if key == "left":
                self.focus = "list"
            elif key == "right":
                if rows := self._rows():
                    self.row = rows[0].id
                    self.focus = "row"
            else:
                boxes = [box.id for box in self._boxes()]
                if boxes:
                    self.box = _move(boxes, self.box, step)
        elif key == "left":
            self.row = ""
            self.focus = "box"
        elif key in ("up", "down"):
            rows = [row.id for row in self._rows()]
            if rows:
                self.row = _move(rows, self.row, step)

    def _page(self, event: KeyPressEvent) -> None:
        distance = max(1, event.app.output.get_size().rows - 5)
        step = -distance if event.key_sequence[0].key == "pageup" else distance
        if self.opened:
            self.panel_offset += step
        elif self.focus == "list":
            entries = [entry.id for entry in self._entries(event.app.output.get_size().columns) if entry.id]
            self.nav = entries[max(0, min(entries.index(self.nav) + step, len(entries) - 1))]
            self.follow = True
        else:
            self.offset += step
            self.follow = False

    def _open(self, _event: KeyPressEvent) -> None:
        if self.opened:
            return
        if self.focus == "list":
            self._choose(self.nav)
        elif self.focus == "box" and (box := self._box()) and box.target:
            self._choose(box.target)
        elif self._details() is not None:
            self.opened = True
            self.panel_offset = 0
            self.notice = ""
            self._refresh()

    def _back(self, event: KeyPressEvent) -> None:
        if self.opened:
            self.opened = False
            self._refresh()
        elif self.entry != self.book.entries[0].id:
            self._choose(self.book.entries[0].id)
            self.focus = "list"
        else:
            event.app.exit()

    def _sidebar(self, screen_width: int, width: int, height: int) -> list[Text]:
        renderer = page_renderer(width, self.color)
        entries = self._entries(screen_width)
        rows = []
        chosen = self.nav if self.focus == "list" else self.entry
        for entry in entries:
            label = renderer.screen_lines(View([Lines([entry.label])]))[0]
            badge = renderer.screen_lines(View([Lines([entry.badge])]))[0]
            prefix = Text(_style.POINTER, _style.POINTER_ROLE) if entry.id == chosen else Text("  ")
            badge = fitted(badge, width // 2)
            room = width - badge.cell_len
            rows.append(padded(prefix.append(fitted(label, room - 3)), room).append(badge))
        at = next((index for index, entry in enumerate(entries) if entry.id == chosen), 0)
        self.nav_offset = _offset(self.nav_offset, len(rows), height, at)
        return rows[self.nav_offset : self.nav_offset + height]

    def _screen(self) -> ANSI:
        size = get_app().output.get_size()
        width, height = size.columns, max(1, size.rows - (2 if size.rows >= 8 else 1))
        renderer = page_renderer(width, self.color)
        if self.reading.loading:
            return ANSI(renderer.inline([Cell("Loading…", role="muted")]))
        wide = width >= 80
        side = min(20, width // 5) if wide else 0
        sidebar_height = height - 2 if wide else max(1, min(5, height // 3))
        sidebar = self._sidebar(width, side if wide else width, sidebar_height)
        if wide:
            sidebar = [Text(" Legion", "section"), Text(), *sidebar]
        else:
            sidebar.append(Text(_style.RULE * width, _style.BORDER))
            height = max(1, height - len(sidebar))
        detail = self._details() if self.opened else None
        panel = width * 2 // 5 if detail is not None and width >= 100 else 0
        content = width - (side + 2 if wide else 0) - (panel + 1 if panel else 0)
        selected = self.box if self.focus == "box" else f"{self.box}/{self.row}" if self.focus == "row" else ""
        board = page_renderer(content, self.color, selected=selected, layout_width=width if not panel else content)
        notices = [Cell(text, role="danger") for text in (self.notice, "Read failed." if self.reading.failed else "") if text]
        main = board.screen_lines(View([Lines(notices), *self.view.pieces], note=self.view.note))
        at = next((index for index, line in enumerate(main) if any(span.style == _style.POINTER_ROLE for span in line.spans)), None)
        self.offset = _offset(self.offset, len(main), height, at if self.follow else None)
        main = main[self.offset : self.offset + height]
        panel_lines = []
        if detail is not None:
            panel_lines = page_renderer((panel or (width - side - 2 if wide else width)) - 2, self.color).screen_lines(detail)
            self.panel_offset = _offset(self.panel_offset, len(panel_lines), height)
            panel_lines = panel_lines[self.panel_offset : self.panel_offset + height]
            if not panel:
                main = panel_lines
        if not wide:
            return ANSI(renderer.screen_text([*sidebar, *main]))
        lines = []
        for index in range(height):
            nav = sidebar[index] if index < len(sidebar) else Text()
            line = padded(nav, side).append("│ ", _style.BORDER)
            line.append(padded(main[index] if index < len(main) else Text(), content))
            if panel:
                line.append("┃ ", "hint").append(panel_lines[index] if index < len(panel_lines) else Text())
            lines.append(line)
        return ANSI(renderer.screen_text(lines))
