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
from legion.console._page_reload import PageReload, start_read
from legion.console._section import Section
from legion.console._view import View

if sys.platform == "win32":
    import msvcrt
else:
    import termios


class Page[T]:
    def __init__(self, view: View, groups: Sequence[ActionGroup[T]] = (), *, color: bool = False, alternate: Page[T] | None = None, switch_label: str = "") -> None:
        self.view = view
        self.groups = groups
        self.color = color
        self.alternate = alternate
        self.switch_label = switch_label
        self.flipped = False
        # The lines of the current row below its first one.
        self.lines_below = 0

    def choose(
        self,
        *,
        first: bool,
        selected: str = "",
        previews: Mapping[str, Cell] | None = None,
        load_previews: Callable[[Callable[[], None]], None] | None = None,
        reload: Callable[[], Page[T]] | None = None,
        reload_interval: float | None = None,
        scroll_view: bool = False,
        back: str = "",
    ) -> Callable[[], T | None] | None:
        # Exit and Back close the page directly, as does Escape on a child page.
        def close() -> None:
            return None

        first_read = not self.groups
        timed = reload_interval is not None
        displayed = self.alternate if self.flipped and self.alternate is not None else self

        leave = back or ("Leave" if first else "Back")
        last = back or ("Exit" if first else "Back")
        back_action: Action[T | None] = Action("", Cell(last, role="side"), close, enter=leave)

        def publish(updated: Page[T]) -> None:
            nonlocal first_read
            self.view, self.groups, self.alternate = updated.view, updated.groups, updated.alternate
            show_rows()
            first_read = False

        reading = PageReload(reload, publish, reload_interval, initial=first_read)
        refresh_action: Action[T | None] = Action("refresh", Cell("Refresh", role="muted"), reading.request, enter="Refresh")
        closing = [back_action] if reload is None or timed else [refresh_action, back_action]
        closing_group = ActionGroup(closing, rule=True, separate_rows=True)
        groups: list[ActionGroup[T | None]] = [*displayed.groups, closing_group]
        actions: dict[str, Action[T | None]] = {}
        order: list[str] = []

        def update_actions() -> None:
            nonlocal actions, order
            actions = {action.id: action for group in groups for action in group.actions if action.run is not None}
            order = list(actions)

        update_actions()
        at = selected if selected and selected in actions else order[0] if reload is None or timed else ""

        def move(event: KeyPressEvent) -> None:
            nonlocal at
            at = order[(order.index(at) + (1 if event.key_sequence[0].key == "down" else -1)) % len(order)]

        def select(event: KeyPressEvent) -> None:
            action = actions[at]
            if action is refresh_action:
                reading.request()
            elif action.enter:
                event.app.exit(result=action.run)

        keys = PageKeys()
        keys.bind(["up", "down"], "Move", move)
        keys.bind("enter", "", select, hint=False)
        keys.hints.append(lambda: self._action_hints(actions[at]))
        self._bind_shortcuts(keys, actions, lambda: actions[at])
        if reload is not None and not timed:
            keys.bind("f5", "Refresh", reading.request)

        render_group = self._group_renderer(groups, previews)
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

        def show_rows(*, reset: bool = False) -> None:
            nonlocal displayed, groups, render_group, at
            displayed = self.alternate if self.flipped and self.alternate is not None else self
            groups = [*displayed.groups, closing_group]
            render_group = self._group_renderer(groups, previews)
            previous_order = order
            update_actions()
            at = order[0] if reset else self._updated_choice(at, previous_order, order, first_read, timed=timed)
            body.vertical_scroll = 0 if reset else body.vertical_scroll

        def switch(_event: KeyPressEvent) -> None:
            self.flipped = not self.flipped
            show_rows(reset=True)

        self._bind_view_switch(keys, switch)
        keys.bind("escape", leave, lambda event: event.app.exit(), eager=True)
        keys.cancel()
        intro = self._choice_intro(keys, lambda: displayed.view, scroll_view, lambda: self._read_notice(reading.loading, reading.failed))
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

    def _bind_view_switch(self, keys: PageKeys, switch: Callable[[KeyPressEvent], None]) -> None:
        if self.alternate is not None:
            other_label = self.alternate.switch_label
            keys.bind("v", "", switch, hint=False)
            keys.hints.append(lambda: caption("v", Cell(self.switch_label if self.flipped else other_label, role="hint")))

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
    def _updated_choice(at: str, order: list[str], new_order: list[str], first_read: bool, *, timed: bool = False) -> str:
        # Refresh has its own place, outside the ordered issue choices.
        choices = (new_order[:-1] or [""]) if timed else [*new_order[:-2], ""]
        # Nobody chose Back while it was the only row.
        if at == "" and (first_read or (timed and len(order) == 1)):
            return choices[0]
        return at if at in new_order else choices[min(order.index(at), len(choices) - 1)]

    @staticmethod
    def _bind_shortcuts[R](keys: PageKeys, actions: Mapping[str, Action[R]], selected: Callable[[], Action[R]]) -> None:
        def shortcut(event: KeyPressEvent) -> None:
            key = event.data.lower()
            for action in selected().shortcuts:
                if action.key and action.key.lower() == key:
                    event.app.exit(result=action.run)
                    return

        for key in dict.fromkeys(shortcut.key.lower() for action in actions.values() for shortcut in action.shortcuts if shortcut.key):
            keys.bind(key, "", shortcut, hint=False)

    def _group_renderer(self, groups: Sequence[ActionGroup[T | None]], previews: Mapping[str, Cell] | None = None) -> Callable[[int, int], list[str]]:
        def render(index: int, width: int, details: Mapping[str, Cell]) -> list[str]:
            group = groups[index]
            if group.listing is not None:
                return page_renderer(width - (3 if group.listing.right_state else 2), self.color).choice_rows(group.listing, [])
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
            content = group.content or (View([Section(group.heading)]) if group.heading else None)
            if not group.actions and content is None and not group.empty:
                continue
            if group.rule:
                fragments.extend(ANSI(renderer.rule()).__pt_formatted_text__())
                fragments.append(("", "\n"))
            elif fragments:
                fragments.append(("", "\n"))
            if content is not None:
                fragments.extend(ANSI(self._render(content, width)).__pt_formatted_text__())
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
