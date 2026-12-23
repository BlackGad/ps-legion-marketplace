from collections.abc import Callable, Sequence
from functools import lru_cache
from io import StringIO

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent, merge_key_bindings
from prompt_toolkit.layout import (
    BufferControl,
    FormattedTextControl,
    HSplit,
    Layout,
    Window,
)
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.styles import Style
from prompt_toolkit.validation import ValidationError

from legion.console._action import Action
from legion.console._cell import Cell
from legion.console._lines import Lines
from legion.console._renderer import Renderer
from legion.console._section import Section
from legion.console._view import View


class Page:
    def __init__(self, view: View, groups: Sequence[Sequence[Action]] = (), *, color: bool = False) -> None:
        self.view = view
        self.groups = [group for group in groups if group]
        self.color = color

    def choose(self, *, first: bool, selected: str = "") -> str | None:
        groups = [*self.groups, [Action("", Cell("Exit" if first else "Back", role="side"))]]
        actions = [action for group in groups for action in group]
        at = next((index for index, action in enumerate(actions) if action.key == selected and selected), 0)
        keys = KeyBindings()

        def move(step: int) -> None:
            nonlocal at
            at = (at + step) % len(actions)

        @keys.add("up")
        def up(_event: KeyPressEvent) -> None:
            move(-1)

        @keys.add("down")
        def down(_event: KeyPressEvent) -> None:
            move(1)

        @keys.add("enter")
        def enter(event: KeyPressEvent) -> None:
            event.app.exit(result=actions[at].key)

        @keys.add("escape", eager=True)
        def escape(event: KeyPressEvent) -> None:
            event.app.exit(result=None)

        @lru_cache(maxsize=1024)
        def render_label(label: Cell, width: int) -> str:
            return self._render(View([Lines([label])]), width)

        control = FormattedTextControl(lambda: self._rows(groups, at, render_label), focusable=True)
        body = Window(control, height=Dimension(min=1, preferred=1), always_hide_cursor=True, cursorline=self.color)
        hint = View([], note=f"↑/↓ Move · Enter Select · Esc {'Leave' if first else 'Back'} · Ctrl+C Cancel")
        heading = self._view_window(lambda: self.view)

        def space() -> Dimension:
            # A small window needs these rows for the list.
            return Dimension.exact(1 if get_app().output.get_size().rows >= 12 else 0)

        layout = Layout(HSplit([heading, Window(height=space), body, Window(height=space), self._view_window(lambda: hint)]), focused_element=body)
        while True:
            result = self._run(layout, keys)
            if result is not None:
                return result or None
            if not first or self._confirm_leave():
                return None

    def _rows(self, groups: Sequence[Sequence[Action]], at: int, render_label: Callable[[Cell, int], str]) -> StyleAndTextTuples:
        width = get_app().output.get_size().columns
        fragments: StyleAndTextTuples = []
        index = 0
        for group in groups:
            if fragments:
                fragments.append(("", "\n"))
            for action in group:
                label = render_label(action.label, width - 2)
                for part, line in enumerate(label.split("\n")):
                    current = index == at and part == 0
                    if current:
                        fragments.append(("[SetCursorPosition]", ""))
                    fragments.append(("class:pointer" if current and self.color else "", "❯ " if current else "  "))
                    fragments.extend(ANSI(line).__pt_formatted_text__())
                    fragments.append(("", "\n"))
                index += 1
        return fragments[:-1]

    def read(self, default: str = "", *, first: bool = False, validate: Callable[[str], None] | None = None) -> str | None:
        buffer = Buffer()
        keys = KeyBindings()

        @keys.add("enter")
        def enter(event: KeyPressEvent) -> None:
            value = buffer.text.strip() if buffer.text else default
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

        @keys.add("escape", eager=True)
        def escape(event: KeyPressEvent) -> None:
            event.app.exit(result=None)

        def message() -> View:
            error = buffer.validation_error
            return View([Lines([Cell(error.message, role="danger")])] if error else [])

        field = Window(BufferControl(buffer), height=1)
        hint = View([], note=f"Enter Continue · Esc {'Leave' if first else 'Back'} · Ctrl+C Cancel")
        heading = View([*self.view.pieces, Lines([Cell(f"Press Enter to use {default}.", role="side")])] if default else self.view.pieces, note=self.view.note)
        layout = Layout(HSplit([self._view_window(lambda: heading), field, self._view_window(message), Window(), self._view_window(lambda: hint)]), focused_element=field)
        while True:
            result = self._run(layout, keys)
            if result is not None or not first or self._confirm_leave():
                return result

    def _confirm_leave(self) -> bool:
        keys = KeyBindings()

        @keys.add("enter")
        def enter(event: KeyPressEvent) -> None:
            event.app.exit(result="leave")

        @keys.add("escape", eager=True)
        def escape(event: KeyPressEvent) -> None:
            event.app.exit(result=None)

        heading = self._view_window(lambda: View([Section("Leave Legion?")]))
        hint = self._view_window(lambda: View([], note="Enter Leave · Esc Stay · Ctrl+C Cancel"))
        return self._run(Layout(HSplit([heading, Window(), hint])), keys) is not None

    def _render(self, view: View, width: int) -> str:
        output = StringIO()
        Renderer(width=width, color=self.color).write(view, output, screen=True)
        return output.getvalue().removesuffix("\n")

    def _view_window(self, view: Callable[[], View]) -> Window:
        control = FormattedTextControl(lambda: ANSI(self._render(view(), get_app().output.get_size().columns)))
        return Window(control, dont_extend_height=True, always_hide_cursor=True)

    def _run(self, layout: Layout, keys: KeyBindings) -> str | None:
        common = KeyBindings()

        @common.add("c-c")
        def cancel(event: KeyPressEvent) -> None:
            event.app.exit(exception=KeyboardInterrupt())

        style = Style.from_dict({"pointer": "ansimagenta bold", "cursor-line": "bg:#173255"}) if self.color else None
        depth = None if self.color else ColorDepth.DEPTH_1_BIT
        app: Application[str | None] = Application(
            layout=layout, key_bindings=merge_key_bindings([keys, common]), full_screen=True, style=style, color_depth=depth, include_default_pygments_style=False
        )
        app.ttimeoutlen = 0.1
        try:
            return app.run()
        finally:
            app.renderer.reset()
