from __future__ import annotations

import asyncio
import ctypes
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future
from contextlib import suppress
from functools import lru_cache, partial
from io import StringIO
from threading import Thread

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.completion import PathCompleter
from prompt_toolkit.data_structures import Point
from prompt_toolkit.document import Document
from prompt_toolkit.filters import Always
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples
from prompt_toolkit.key_binding import KeyPressEvent
from prompt_toolkit.key_binding.bindings.completion import generate_completions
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
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.validation import ValidationError

from legion.console import _style
from legion.console._action import Action
from legion.console._action_group import ActionGroup
from legion.console._cell import Cell
from legion.console._danger_box import DangerBox
from legion.console._lines import Lines
from legion.console._list_piece import ListPiece
from legion.console._page_keys import PageKeys, caption, page_renderer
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
        self._pending_reload: Future[Page[T] | None] | None = None
        # The lines of the current row below its first one.
        self.lines_below = 0

    def choose(
        self,
        *,
        first: bool,
        selected: str = "",
        previews: Mapping[str, Cell] | None = None,
        refresh: Callable[[Callable[[], None]], None] | None = None,
        reload: Callable[[], Page[T] | None] | None = None,
        scroll_view: bool = False,
        back: str = "",
    ) -> Callable[[], T | None] | None:
        # Exit and Back close the page directly, as does Escape on a child page.
        def close() -> None:
            return None

        leave = back or ("Leave" if first else "Back")
        last = back or ("Exit" if first else "Back")
        back_group: ActionGroup[T | None] = ActionGroup([Action("", Cell(last, role="side"), close, enter=leave)], rule=True)
        groups: list[ActionGroup[T | None]] = [*self.groups, back_group]
        actions = {action.id: action for group in groups for action in group.actions if action.run is not None}
        order = list(actions)
        at = selected if selected and selected in actions else order[0]
        keys = PageKeys()
        view = self.view
        next_page: Page[T] | None = None
        failed = shown_failed = False
        waiting_for_first = reload is not None

        def move(event: KeyPressEvent) -> None:
            nonlocal at
            at = order[(order.index(at) + (1 if event.key_sequence[0].key == "down" else -1)) % len(order)]
            if at == order[0]:
                body.vertical_scroll = 0

        def select(event: KeyPressEvent) -> None:
            event.app.exit(result=actions[at].run)

        def escape(event: KeyPressEvent) -> None:
            event.app.exit()

        def selected_hints() -> list[Cell]:
            action = actions[at]
            return [
                *caption("enter", Cell(action.enter, role=action.label.role if action.label.role == "danger" else "hint")),
                *(cell for shortcut in action.shortcuts if shortcut.key for cell in caption(shortcut.key, shortcut.label)),
            ]

        keys.bind(["up", "down"], "Move", move)
        keys.bind("enter", "", select, hint=False)
        keys.hints.append(selected_hints)

        self._bind_shortcuts(keys, actions, lambda: actions[at], live=reload is not None)
        keys.bind("escape", leave, escape, eager=True)
        keys.cancel()

        render_group = self._group_renderer(groups, previews)
        control = FormattedTextControl(lambda: self._rows(groups, at, render_group), focusable=True)
        body = Window(
            control,
            height=Dimension(min=1, preferred=1),
            get_vertical_scroll=(lambda window: 0 if at == order[0] else window.vertical_scroll) if reload is None else None,
            # Keep the whole current row in sight.
            scroll_offsets=ScrollOffsets(bottom=lambda: self.lines_below),
            always_hide_cursor=True,
            wrap_lines=False,
        )

        intro = self._choice_intro(keys, lambda: view, scroll_view, failed=(lambda: shown_failed) if reload is not None else None)
        layout = Layout(HSplit([*intro, body, keys.window(self.color)]), focused_element=body)

        def before_render(_app: Application[Callable[[], T | None] | None]) -> None:
            nonlocal next_page, view, groups, render_group, actions, at, order, shown_failed, waiting_for_first
            # Replace the rows and their actions together, when the terminal draws them.
            shown_failed = failed
            if next_page is None:
                return
            view = next_page.view
            groups = [*next_page.groups, back_group]
            next_page = None
            render_group = self._group_renderer(groups, previews)
            actions = {action.id: action for group in groups for action in group.actions if action.run is not None}
            new_order = list(actions)
            at = self._updated_selection(selected, waiting_for_first, at, order, new_order)
            waiting_for_first = False
            order = new_order

        def ready(page: Page[T] | None, read_failed: bool) -> bool:
            nonlocal next_page, failed
            next_page = page or next_page
            failed = read_failed
            return next_page is not None or failed != shown_failed

        def after_render(app: Application[Callable[[], T | None] | None]) -> None:
            nonlocal observing
            if refresh is not None and not observing:
                observing = True
                refresh(app.invalidate)

        start = partial(self._start_poll, reload, ready, before_render)
        while True:
            observing = False
            result: Callable[[], T | None] | None = self._run(layout, keys, after_render=after_render, start=start)
            if result is not None or not first or self._confirm_leave():
                return None if result is close else result

    def _choice_intro(self, keys: PageKeys, view: Callable[[], View], scroll: bool, *, failed: Callable[[], bool] | None) -> list[Window]:
        heading = self._scroll_view(keys, view) if scroll else self._view_window(view)

        def space() -> Dimension:
            # A small window needs these rows for the list.
            return Dimension.exact(int((failed is not None and failed()) or get_app().output.get_size().rows >= 12))

        if failed is not None:
            warning = View([Lines([Cell("Read failed. Retrying.", role="danger")])])
            message = self._view_window(lambda: warning if failed() else View([]))
            message.height = space
            return [heading, message]
        return [heading, Window(height=space)] if self.view.pieces or self.view.note else []

    @staticmethod
    def _updated_selection(selected: str, first_read: bool, at: str, old_order: list[str], new_order: list[str]) -> str:
        if first_read:
            return selected if selected and selected in new_order else new_order[0]
        if at in new_order:
            return at
        return new_order[min(old_order.index(at), len(new_order) - 1)]

    @staticmethod
    def _bind_shortcuts[R](keys: PageKeys, actions: Mapping[str, Action[R]], selected: Callable[[], Action[R]], *, live: bool) -> None:
        def shortcut(event: KeyPressEvent) -> None:
            key = event.data.lower()
            for action in selected().shortcuts:
                if action.key and action.key.lower() == key:
                    event.app.exit(result=action.run)
                    return

        if live:
            keys.bind("<any>", "", shortcut, hint=False)
        else:
            for key in dict.fromkeys(shortcut.key.lower() for action in actions.values() for shortcut in action.shortcuts if shortcut.key):
                keys.bind(key, "", shortcut, hint=False)

    def _start_poll(
        self,
        load: Callable[[], Page[T] | None] | None,
        ready: Callable[[Page[T] | None, bool], bool],
        before_render: Callable[[Application[Callable[[], T | None] | None]], None],
    ) -> None:
        if load is not None:
            app = get_app()
            app.before_render += before_render
            app.create_background_task(self._poll(load, ready))

    async def _poll(self, load: Callable[[], Page[T] | None], ready: Callable[[Page[T] | None, bool], bool]) -> None:
        app = get_app()
        # A previous visit can close while its last read is still finishing.
        if self._pending_reload is not None:
            with suppress(Exception):
                await asyncio.wrap_future(self._pending_reload)
        while not app.is_done:
            result: Future[Page[T] | None] = Future()
            self._pending_reload = result
            self._start_read(load, result)
            try:
                page = await asyncio.wrap_future(result)
            except Exception:
                changed = ready(None, True)
            else:
                changed = ready(page, False)
            self._pending_reload = None
            if changed:
                app.invalidate()
            await asyncio.sleep(2)

    @staticmethod
    def _start_read[R](load: Callable[[], R], result: Future[R]) -> None:
        def read() -> None:
            try:
                result.set_result(load())
            except Exception as error:
                result.set_exception(error)

        result.set_running_or_notify_cancel()
        Thread(target=read, daemon=True).start()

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
            if not group.actions and not group.heading and not group.empty:
                continue
            if group.rule:
                fragments.extend(ANSI(renderer.rule()).__pt_formatted_text__())
                fragments.append(("", "\n"))
            elif fragments:
                fragments.append(("", "\n"))
            if group.heading:
                fragments.extend(ANSI(self._render(View([Section(group.heading)]), width)).__pt_formatted_text__())
                fragments.append(("", "\n"))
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
                current = action.id == at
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
                    self._start_read(load, result)
            if result.done() and result.exception() is not None and not app.is_done:
                app.exit()

        layout = Layout(HSplit([self._view_window(lambda: self.view), body, Window(height=1), self._back_row(), keys.window(self.color)]), focused_element=body)
        self._run(layout, keys, after_render=after_render)
        if result.done():
            result.result()
        return result

    # Shows the view until `done` answers yes or the owner goes back.
    def watch(self, done: Callable[[], bool]) -> None:
        keys = PageKeys()

        def back(event: KeyPressEvent) -> None:
            event.app.exit()

        body = self._scrolling(keys, lambda width: self._render(self.view, width))
        body.dont_extend_height = Always()
        keys.bind("enter", "", back, hint=False)
        keys.bind("escape", "Back", back, eager=True)
        keys.cancel()
        layout = Layout(HSplit([body, self._back_row(), Window(), keys.window(self.color)]), focused_element=body)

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
    ) -> str | None:
        buffer = Buffer(document=Document(default, cursor_position=len(default)) if prefill else None, completer=PathCompleter(only_directories=True) if folders else None)
        keys = PageKeys()
        if folders:
            keys.bind("tab", "Complete folder", generate_completions)

        def enter(event: KeyPressEvent) -> None:
            value = buffer.text if prefill or prompt else (buffer.text.strip() if buffer.text else default)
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
        depth = None if self.color else ColorDepth.DEPTH_1_BIT
        app: Application[R] = Application(
            layout=layout,
            key_bindings=keys.bindings,
            full_screen=True,
            color_depth=depth,
            include_default_pygments_style=False,
            after_render=after_render,
        )
        app.ttimeoutlen = 0.1
        return app.run(pre_run=start)


def confirm_danger(box: DangerBox, *, color: bool, note: str = "") -> bool:
    return Page(View([box], note=note), color=color).read(prompt=f"Type yes to {box.confirmation}:", scroll=True) == "yes"


def discard_terminal_input() -> None:
    with suppress(OSError, ValueError):
        fd = sys.stdin.fileno()
        if not os.isatty(fd):
            return
        if sys.platform == "win32":
            ctypes.WinDLL("kernel32").FlushConsoleInputBuffer(ctypes.c_void_p(msvcrt.get_osfhandle(fd)))
        else:
            termios.tcflush(fd, termios.TCIFLUSH)
