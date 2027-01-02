from __future__ import annotations

import asyncio
import ctypes
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from contextlib import suppress
from functools import lru_cache
from io import StringIO

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import PathCompleter
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Always
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples
from prompt_toolkit.key_binding import KeyPressEvent
from prompt_toolkit.key_binding.bindings.completion import generate_completions
from prompt_toolkit.keys import Keys
from prompt_toolkit.layout import (
    BufferControl,
    FormattedTextControl,
    HSplit,
    Layout,
    ScrollOffsets,
    Window,
)
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.layout.processors import BeforeInput, PasswordProcessor
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.validation import ValidationError

from legion.console import _style
from legion.console._action import Action
from legion.console._action_group import ActionGroup
from legion.console._cell import Cell
from legion.console._danger_box import DangerBox
from legion.console._lines import Lines
from legion.console._list_piece import ListPiece
from legion.console._page_keys import (
    PageKeys,
    caption,
    page_renderer,
    run_page,
)
from legion.console._page_reload import PageReload, start_read
from legion.console._section import Section
from legion.console._view import View

if sys.platform == "win32":
    import msvcrt
else:
    import termios


class Page[T]:
    def __init__(self, view: View, groups: Sequence[ActionGroup[T]] = (), *, color: bool = False) -> None:
        self.view = view
        self.groups = groups
        self.color = color
        # The lines of the current row below its first one.
        self.lines_below = 0

    def choose(
        self,
        *,
        first: bool,
        selected: str = "",
        previews: Mapping[str, Cell] | None = None,
        load_previews: Callable[[Callable[[], None]], None] | None = None,
        reload: Callable[[], Page[T] | None] | None = None,
        manual_refresh: bool = True,
        # Read again after this many seconds. Without it, the owner asks for a refresh.
        every: float | None = None,
        scroll_view: bool = False,
        back: str = "",
    ) -> Callable[[], T | None] | None:
        # Exit and Back close the page directly, as does Escape on a child page.
        def close() -> None:
            return None

        first_read = not self.groups
        manual = reload is not None and every is None and manual_refresh

        leave = back or ("Leave" if first else "Back")
        last = back or ("Exit" if first else "Back")
        back_action: Action[T | None] = Action("", Cell(last, role="side"), close, enter=leave)

        def publish(updated: Page[T] | None) -> None:
            nonlocal first_read, at
            if updated is None:
                get_app().exit()
                return
            self.view, self.groups = updated.view, updated.groups
            previous_defaults = defaults
            update_rows()
            if manual:
                at = self._updated_choice(at, previous_defaults, defaults, order, first_read)
            elif at not in order:
                # No other action may slip under the owner's key.
                at = ""
            first_read = False

        reading = PageReload(reload, publish, every, initial=first_read)
        refresh_action: Action[T | None] = Action("refresh", Cell("Refresh", role="muted"), lambda: None, enter="Refresh", stay=True, default_focus=False)
        closing = [refresh_action, back_action] if manual else [back_action]
        closing_group = ActionGroup(closing, rule=True, separate_rows=True)
        groups: list[ActionGroup[T | None]]
        render_group: Callable[[int, int], list[str]]
        actions: dict[str, Action[T | None]] = {}
        order: list[str] = []
        defaults: list[str] = []

        def update_rows() -> None:
            nonlocal groups, render_group, actions, order, defaults
            groups = [*self.groups, closing_group]
            render_group = self._group_renderer(groups, previews)
            actions = {action.id: action for group in groups for action in group.actions if action.run is not None}
            order = list(actions)
            defaults = [identity for identity, action in actions.items() if action.default_focus]

        update_rows()
        at = selected if selected and selected in actions else "" if manual else order[0]

        def move(event: KeyPressEvent) -> None:
            nonlocal at
            at = order[(order.index(at) + (1 if event.key_sequence[0].key == "down" else -1)) % len(order)]

        def select(event: KeyPressEvent) -> None:
            self._select(actions[at], event, reading.request)

        keys = PageKeys()
        keys.bind(["up", "down"], "Move", move)
        keys.bind("enter", "", select, hint=False)
        self._bind_shortcuts(keys, lambda: actions[at])
        if manual:
            keys.bind("f5", "Refresh", reading.request)

        control = FormattedTextControl(lambda: self._rows(groups, at, render_group), focusable=True)
        body = Window(
            control,
            height=Dimension(min=1, preferred=1),
            get_vertical_scroll=lambda window: 0 if at == order[0] else window.vertical_scroll,
            # Keep the whole current row in sight.
            scroll_offsets=ScrollOffsets(bottom=lambda: self.lines_below),
            always_hide_cursor=True,
            wrap_lines=False,
        )

        keys.bind("escape", leave, lambda event: event.app.exit(), eager=True)
        keys.cancel()
        intro = self._choice_intro(keys, lambda: self.view, scroll_view, lambda: self._read_notice(reading.loading and manual_refresh, reading.failed and manual_refresh))
        layout = Layout(HSplit([*intro, body, keys.window(self.color)]), focused_element=body)

        def after_render(app: Application[Callable[[], T | None] | None]) -> None:
            app.after_render -= after_render
            if load_previews is not None:
                load_previews(app.invalidate)
            reading.watch(app)

        while True:
            result: Callable[[], T | None] | None = self._run(layout, keys, after_render=after_render)
            if result is not None or not first or self._confirm_leave():
                return None if result is close else result

    @staticmethod
    def _select(action: Action[T | None], event: KeyPressEvent, refresh: Callable[[], None]) -> None:
        if action.stay and action.run is not None:
            action.run()
            refresh()
        elif action.enter:
            event.app.exit(result=action.run)

    def _bind_shortcuts(self, keys: PageKeys, selected: Callable[[], Action[T | None]]) -> None:
        keys.hints.append(lambda: self._action_hints(selected()))

        @keys.bindings.add(Keys.Any)
        def shortcut(event: KeyPressEvent) -> None:
            key = event.data.lower()
            for action in selected().shortcuts:
                if action.key and action.key.lower() == key:
                    event.app.exit(result=action.run)
                    return

    def _choice_intro(self, keys: PageKeys, view: Callable[[], View], scroll: bool, notice: Callable[[], View]) -> list[Window]:
        if not (self.view.pieces or self.view.note):
            return []
        heading = self._scroll_view(keys, view) if scroll else self._view_window(view)
        status = self._view_window(notice)
        status.height = lambda: Dimension.exact(int(bool(notice().pieces) or get_app().output.get_size().rows >= 12))
        return [heading, status]

    @staticmethod
    def _action_hints(action: Action[T | None]) -> list[Cell]:
        return [
            *(caption("enter", Cell(action.enter, role=action.label.role if action.label.role == "danger" else "hint")) if action.enter else []),
            *(cell for shortcut in action.shortcuts if shortcut.key for cell in caption(shortcut.key, shortcut.label)),
        ]

    @staticmethod
    def _read_notice(reading: bool, failed: bool) -> View:
        cells = [Cell("Read failed.", role="danger")] if failed else []
        if reading:
            cells.append(Cell(f"{' ' if failed else ''}Loading{_style.ELLIPSIS}", role="muted"))
        return View([Lines([Cell(parts=cells)])] if cells else [])

    @staticmethod
    def _updated_choice(at: str, previous_defaults: list[str], defaults: list[str], order: list[str], first_read: bool) -> str:
        if at == "" and first_read:
            return defaults[0]
        if at in order:
            return at
        if at in previous_defaults:
            return defaults[min(previous_defaults.index(at), len(defaults) - 1)]
        return ""

    def _group_renderer(self, groups: Sequence[ActionGroup[T | None]], previews: Mapping[str, Cell] | None = None) -> Callable[[int, int], list[str]]:
        def render(index: int, width: int, details: Mapping[str, Cell]) -> list[str]:
            group = groups[index]
            rows = []
            for action in group.actions:
                row = [action.label, *action.cells]
                if detail := details.get(action.id):
                    row.append(detail)
                rows.append(row)
                rows.extend(action.detail_rows)
            labels = iter(page_renderer(width - (3 if group.right_state else 2), self.color).choice_rows(ListPiece(group.columns, rows, right_state=group.right_state), group.compact_columns))
            result = [next(labels)] if group.columns and rows else []
            for action in group.actions:
                result.append("\n".join(filter(None, (next(labels) for _ in range(1 + len(action.detail_rows))))))
            return result

        @lru_cache(maxsize=32)
        def static_rows(index: int, width: int) -> list[str]:
            return render(index, width, {})

        def group_rows(index: int, width: int) -> list[str]:
            details = {action.id: previews[action.id] for action in groups[index].actions if previews is not None and action.id in previews}
            return render(index, width, details) if details else static_rows(index, width)

        return group_rows

    def _rows(self, groups: Sequence[ActionGroup[T | None]], at: str, render_group: Callable[[int, int], list[str]]) -> StyleAndTextTuples:
        width = get_app().output.get_size().columns
        renderer = page_renderer(width, self.color)
        fragments: StyleAndTextTuples = []
        surface = _style.selection_background(renderer.screen_colors) if renderer.color else ""
        pointer = ANSI(renderer.inline([Cell(_style.POINTER, role="owner")])).__pt_formatted_text__()
        for index, group in enumerate(groups):
            content = View([Section(group.heading)]) if group.heading else None
            if not group.actions and content is None and not group.empty:
                continue
            if fragments:
                fragments.append(("", "\n"))
            if group.rule:
                fragments.extend(ANSI(renderer.rule()).__pt_formatted_text__())
                fragments.append(("", "\n"))
            if content is not None:
                fragments.extend(ANSI(self._render(content, width)).__pt_formatted_text__())
                fragments.append(("", "\n\n"))
            if not group.actions and group.empty:
                empty = View([Lines([Cell(group.empty, role="side")])])
                fragments.extend(ANSI(self._render(empty, width)).__pt_formatted_text__())
                fragments.append(("", "\n"))
            labels = render_group(index, width) if group.actions else []
            if group.columns and labels:
                columns, *labels = labels
                if columns:
                    fragments.append(("", "  "))
                    fragments.extend(ANSI(columns).__pt_formatted_text__())
                    fragments.append(("", "\n"))
            for action, label in zip(group.actions, labels, strict=True):
                if action is not group.actions[0] and (group.separate_rows or action.label.mark == "add"):
                    fragments.append(("", "\n"))
                current = action.id == at and action.run is not None
                lines = label.split("\n")
                if current:
                    fragments.append(("[SetCursorPosition]", ""))
                    if action.help:
                        lines += self._render(View([Lines([Cell(action.help, role="side")])]), width - 2).split("\n")
                    self.lines_below = len(lines) - 1
                background = surface if current else ""
                for line, value in enumerate(lines):
                    start = pointer if current and line == 0 else [("", "  ")]
                    cells = [*start, *ANSI(value).__pt_formatted_text__()]
                    fragments.extend((f"{background} {style}", text) for style, text, *_ in cells)
                    if background:
                        used = sum(get_cwidth(text) for _, text, *_ in cells)
                        fragments.append((background, " " * max(0, width - used)))
                    fragments.append(("", "\n"))
        return fragments[:-1]

    # Paint the loading message before starting the report reader.
    def show(self, load: Callable[[], View], *, pending: Future[View] | None = None) -> Future[View]:
        result: Future[View] = pending if pending is not None else Future()
        keys = PageKeys()

        @lru_cache(maxsize=8)
        def render(loaded: bool, width: int) -> str:
            return self._render(result.result() if loaded else View([Lines([f"Loading{_style.ELLIPSIS}"])]), width)

        body = self._scrolling(keys, lambda width: render(result.done() and result.exception() is None, width))

        def back(event: KeyPressEvent) -> None:
            event.app.exit()

        keys.bind(["enter", "escape"], "Back", back, eager=True)
        keys.cancel()

        observing = False

        def after_render(app: Application[str | None]) -> None:
            nonlocal observing
            if not observing:
                observing = True
                result.add_done_callback(lambda _result: app.invalidate())
                if pending is None:
                    start_read(load, result)
            if result.done() and result.exception() is not None and not app.is_done:
                app.exit()

        layout = Layout(HSplit([self._view_window(lambda: self.view), body, Window(height=1), self._back_row(), keys.window(self.color)]), focused_element=body)
        self._run(layout, keys, after_render=after_render)
        if result.done():
            result.result()
        return result

    # Shows the view until `done` answers yes or the owner goes back.
    def watch(self, done: Callable[[], bool], *, cancellable: bool = True) -> None:
        keys = PageKeys()

        def back(event: KeyPressEvent) -> None:
            event.app.exit()

        body = self._scrolling(keys, lambda width: self._render(self.view, width))
        body.dont_extend_height = Always()
        footer = [Window(height=1), self._back_row()] if cancellable else []
        if cancellable:
            keys.bind("enter", "", back, hint=False)
            keys.bind("escape", "Back", back, eager=True)
        keys.cancel()
        layout = Layout(HSplit([body, *footer, Window(), keys.window(self.color)]), focused_element=body)

        async def wait() -> None:
            app = get_app()
            # The answer comes from another process, so ask again and again.
            while True:
                if await asyncio.to_thread(done):
                    break
                await asyncio.sleep(1)
            if not app.is_done:
                app.exit()

        def start() -> None:
            get_app().create_background_task(wait())

        self._run(layout, keys, start=start)

    def read(
        self,
        default: str = "",
        *,
        first: bool = False,
        validate: Callable[[str], object] | None = None,
        prefill: bool = False,
        prompt: str = "",
        folders: bool = False,
        scroll: bool = False,
        secret: bool = False,
        max_length: int | None = None,
        accept: Callable[[str], bool] | None = None,
        suggest: Callable[[str], str] | None = None,
    ) -> str | None:
        def limit(buffer: Buffer) -> None:
            if max_length is not None and len(buffer.text) > max_length:
                buffer.document = Document(buffer.text[:max_length], cursor_position=min(buffer.cursor_position, max_length))

        initial = default[:max_length] if prefill else ""
        buffer = Buffer(
            document=Document(initial, cursor_position=len(initial)),
            completer=PathCompleter(only_directories=True) if folders else None,
            on_text_changed=limit if max_length is not None else None,
        )
        keys = PageKeys()
        if folders:
            keys.bind("tab", "Complete folder", generate_completions)

        def enter(event: KeyPressEvent) -> None:
            value = buffer.text if prefill or prompt else (buffer.text.strip() if buffer.text else default)
            if accept is not None and not accept(value):
                buffer.reset()
                return
            try:
                if validate is not None:
                    validate(value)
            except ValueError as error:
                buffer.validation_error = ValidationError(cursor_position=buffer.cursor_position, message=str(error))
                return
            except Exception as error:
                event.app.exit(exception=error)
                return
            event.app.exit(result=value)

        def escape(event: KeyPressEvent) -> None:
            event.app.exit(result=None)

        def message() -> View:
            error = buffer.validation_error
            return View([Lines([Cell(error.message, role="danger")])] if error else [])

        def input_prompt() -> ANSI:
            renderer = page_renderer(get_app().output.get_size().columns, self.color)
            return ANSI(renderer.inline([Cell(_style.POINTER, role="owner"), Cell(prompt)]) + " ")

        field = Window(BufferControl(buffer, input_processors=[PasswordProcessor()] if secret else [BeforeInput(input_prompt)] if prompt else None), height=1)
        keys.bind("enter", "Continue", enter)
        self._read_suggestion(keys, buffer, suggest, enter)
        keys.bind("escape", "Leave" if first else "Back", escape, eager=True)
        keys.cancel()
        heading = View([*self.view.pieces, Lines([Cell(f"Press Enter to use {default}.", role="side")])] if default and not prefill else self.view.pieces, note=self.view.note)
        if scroll:
            top = self._scrolling(keys, lambda width: self._render(heading, width))
            top.dont_extend_height = Always()
        else:
            top = self._view_window(lambda: heading)
        layout = Layout(HSplit([top, field, self._view_window(message), Window(), keys.window(self.color)]), focused_element=field)
        while True:
            result: str | None = self._run(layout, keys)
            if result is not None or not first or self._confirm_leave():
                return result

    @staticmethod
    def _read_suggestion(keys: PageKeys, buffer: Buffer, suggest: Callable[[str], str] | None, enter: Callable[[KeyPressEvent], None]) -> None:
        if suggest is None:
            return

        def use_suggestion(event: KeyPressEvent) -> None:
            if buffer.validation_error is not None:
                value = suggest(buffer.text)
                buffer.document = Document(value, cursor_position=len(value))
                enter(event)

        keys.bind("f2", "", use_suggestion, hint=False)
        keys.hints.append(lambda: caption("f2", Cell(f"Use {suggest(buffer.text)}", role="hint")) if buffer.validation_error else [])

    def _confirm_leave(self) -> bool:
        keys = PageKeys()

        def enter(event: KeyPressEvent) -> None:
            event.app.exit(result="leave")

        def escape(event: KeyPressEvent) -> None:
            event.app.exit(result=None)

        heading = self._view_window(lambda: View([Section("Leave Legion?")]))
        keys.bind("enter", "Leave", enter)
        keys.bind("escape", "Stay", escape, eager=True)
        keys.cancel()
        return self._run(Layout(HSplit([heading, Window(), keys.window(self.color)])), keys) is not None

    def _render(self, view: View, width: int) -> str:
        output = StringIO()
        page_renderer(width, self.color).write(view, output, screen=True)
        return output.getvalue().removesuffix("\n")

    def _scrolling(self, keys: PageKeys, render: Callable[[int], str]) -> Window:
        # Text that can be taller than its window: up and down move it by a line.
        line = 0

        def content() -> StyleAndTextTuples:
            fragments: StyleAndTextTuples = []
            lines = render(get_app().output.get_size().columns).split("\n")
            for index, text in enumerate(lines):
                if index == min(line, len(lines) - 1):
                    fragments.append(("[SetCursorPosition]", ""))
                fragments.extend(ANSI(text).__pt_formatted_text__())
                fragments.append(("", "\n"))
            return fragments[:-1]

        def scroll(event: KeyPressEvent) -> None:
            nonlocal line
            if info := window.render_info:
                last = max(0, info.content_height - info.window_height)
                line = min(last, max(0, line + (1 if event.key_sequence[0].key == "down" else -1)))

        keys.bind(["up", "down"], "Scroll", scroll)
        window = Window(FormattedTextControl(content, focusable=True), always_hide_cursor=True, get_vertical_scroll=lambda _window: line)
        return window

    def _back_row(self) -> Window:
        # The Back line of a page that has no list of its own.
        groups = [ActionGroup([Action("", Cell("Back", role="side"), lambda: None)], rule=True)]
        render_group = self._group_renderer(groups)
        return Window(FormattedTextControl(lambda: self._rows(groups, "", render_group)), dont_extend_height=True)

    def _view_window(self, view: Callable[[], View], *, scroll: Callable[[], int] | None = None) -> Window:
        current = view()

        def render(width: int) -> str:
            return self._render(current, width)

        cached_render = lru_cache(maxsize=1)(render)

        def text() -> str:
            nonlocal current
            width = get_app().output.get_size().columns
            if scroll is None:
                return self._render(view(), width)
            updated = view()
            if updated is not current:
                current = updated
                cached_render.cache_clear()
            return cached_render(width)

        cursor = (lambda: Point(x=0, y=min(scroll(), text().count("\n")))) if scroll is not None else None
        control = FormattedTextControl(lambda: ANSI(text()), get_cursor_position=cursor)
        return Window(control, dont_extend_height=True, always_hide_cursor=True, get_vertical_scroll=(lambda _window: scroll()) if scroll is not None else None)

    def _scroll_view(self, keys: PageKeys, view: Callable[[], View]) -> Window:
        line = 0
        window = self._view_window(view, scroll=lambda: line)
        # Leave room for the action list and the key hints.
        window.height = lambda: Dimension(max=max(1, get_app().output.get_size().rows - 8))

        def scroll(event: KeyPressEvent) -> None:
            nonlocal line
            if info := window.render_info:
                step = max(1, info.window_height - 1)
                last = max(0, info.content_height - info.window_height)
                line = min(last, max(0, line + (step if event.key_sequence[0].key == "pagedown" else -step)))

        keys.bind(["pageup", "pagedown"], "Scroll", scroll)
        return window

    def _run[R](
        self,
        layout: Layout,
        keys: PageKeys,
        *,
        after_render: Callable[[Application[R]], None] | None = None,
        start: Callable[[], None] | None = None,
    ) -> R:
        return run_page(layout, keys, color=self.color, after_render=after_render, start=start)


def confirm_danger(box: DangerBox, *, color: bool, note: str = "", title: str = "") -> bool:
    pieces = [Section(title), Lines([""]), box] if title else [box]
    return (
        Page(View(pieces, note=note), color=color).read(
            prompt=f"Type yes to {box.confirmation}:",
            scroll=True,
            accept=lambda value: value.strip().lower() == "yes",
        )
        is not None
    )


def discard_terminal_input() -> None:
    with suppress(OSError, ValueError):
        fd = sys.stdin.fileno()
        if not os.isatty(fd):
            return
        if sys.platform == "win32":
            ctypes.WinDLL("kernel32").FlushConsoleInputBuffer(ctypes.c_void_p(msvcrt.get_osfhandle(fd)))
        else:
            termios.tcflush(fd, termios.TCIFLUSH)
