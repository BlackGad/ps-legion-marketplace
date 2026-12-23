from io import StringIO

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples
from prompt_toolkit.key_binding import KeyPressEvent
from prompt_toolkit.layout import (
    ConditionalContainer,
    DynamicContainer,
    HSplit,
    Layout,
    Window,
)
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.styles import DynamicStyle, Style
from prompt_toolkit.widgets import Box, Frame, TextArea

from legion.console import _style
from legion.console._cell import Cell
from legion.console._page_keys import PageKeys, caption, page_renderer
from legion.console._section import Section
from legion.console._view import View

_CHOICES = ["Save", "Discard", "Continue editing"]


class TextPage:
    def __init__(self, title: str, explanation: str, text: str, *, limit: int | None = None, color: bool = False) -> None:
        self.title = title
        self.explanation = explanation
        self.text = text
        self.limit = limit
        self.color = color

    def edit(self) -> str | None:
        area = TextArea(text=self.text, height=Dimension(min=1, preferred=3))
        area.buffer.cursor_position = len(self.text)
        editor_keys = PageKeys()
        choice_keys = PageKeys()
        selected = 0
        error = ""

        def finish(event: KeyPressEvent) -> None:
            nonlocal selected
            if area.text == self.text:
                event.app.exit()
                return
            selected = 0
            event.app.layout.focus(choices)

        def move(event: KeyPressEvent) -> None:
            nonlocal selected
            step = 1 if event.key_sequence[0].key == "down" else -1
            selected = (selected + step) % len(_CHOICES)

        def resume(event: KeyPressEvent) -> None:
            event.app.layout.focus(area)

        def choose(event: KeyPressEvent) -> None:
            nonlocal error
            if selected == 1:
                event.app.exit()
            elif selected == 2:
                resume(event)
            elif self.limit is not None and len(area.text) > self.limit:
                error = f"Shorten the text to {self.limit} characters before saving."
                resume(event)
            else:
                event.app.exit(result=area.text)

        editor_keys.hints.append(lambda: caption("enter", Cell("New line", role="hint")))
        editor_keys.bind("escape", "Finish", finish, eager=True)
        choice_keys.bind(["up", "down"], "Move", move)
        choice_keys.bind("enter", "Choose", choose)
        choice_keys.bind("escape", "Continue editing", resume, eager=True)
        cancel = PageKeys()
        cancel.cancel()
        choosing = Condition(lambda: get_app().layout.has_focus(choices))

        footer = self._footer(editor_keys)

        def editor_rows() -> int:
            size = get_app().output.get_size()
            return size.rows - self._hint_lines(footer) - int(self.limit is not None)

        choices = Window(FormattedTextControl(lambda: self._options(selected), focusable=True), always_hide_cursor=True)
        box = Box(Frame(Box(area, padding=0, padding_left=1, padding_right=1)), padding=0, padding_left=2, padding_right=2)
        editor = HSplit(
            [
                ConditionalContainer(
                    Window(FormattedTextControl(lambda: self._inline(Cell("  " + self.explanation, role=_style.NOTE))), height=1),
                    filter=Condition(lambda: editor_rows() >= 3),
                ),
                ConditionalContainer(Window(height=1), filter=Condition(lambda: editor_rows() >= 7)),
                DynamicContainer(lambda: box if editor_rows() >= 5 else area),
                Window(FormattedTextControl(lambda: self._status(len(area.text), error)), height=0 if self.limit is None else Dimension(min=1), dont_extend_height=True),
                footer,
            ],
            key_bindings=editor_keys.bindings,
        )
        menu = HSplit([choices, self._footer(choice_keys)], key_bindings=choice_keys.bindings)
        layout = Layout(
            HSplit(
                [
                    Window(FormattedTextControl(self._heading), height=1),
                    ConditionalContainer(editor, filter=~choosing),
                    ConditionalContainer(menu, filter=choosing),
                ]
            ),
            focused_element=area,
        )
        app: Application[str | None] = Application(
            layout=layout,
            key_bindings=cancel.bindings,
            style=DynamicStyle(lambda: Style.from_dict({"frame.border": self._border_style()})),
            full_screen=True,
            color_depth=None if self.color else ColorDepth.DEPTH_1_BIT,
            include_default_pygments_style=False,
        )
        app.ttimeoutlen = 0.1
        return app.run()

    @staticmethod
    def _hint_lines(footer: Window) -> int:
        size = get_app().output.get_size()
        return footer.content.create_content(size.columns, size.rows).line_count

    def _footer(self, keys: PageKeys) -> Window:
        footer = keys.window(self.color)
        footer.height = lambda: Dimension.exact(self._hint_lines(footer))
        return footer

    def _options(self, selected: int) -> StyleAndTextTuples:
        renderer = page_renderer(get_app().output.get_size().columns, self.color)
        pointer = _style.pointer_style(renderer.screen_colors) if renderer.color else ""
        result: StyleAndTextTuples = []
        for index, choice in enumerate(_CHOICES):
            if index:
                result.append(("", "\n"))
            if index == selected:
                result.extend([("[SetCursorPosition]", ""), (pointer, _style.POINTER)])
            else:
                result.append(("", "  "))
            result.append(("", choice))
        return result

    def _status(self, length: int, error: str) -> ANSI:
        value, role = "", _style.NOTE
        if self.limit is not None:
            value = f"{length} of {self.limit}"
            if length > self.limit:
                role = "danger"
                if error:
                    value += _style.SEPARATOR + error
        return self._inline(Cell(value, role=role))

    def _border_style(self) -> str:
        renderer = page_renderer(get_app().output.get_size().columns, self.color)
        if not renderer.color:
            return ""
        return _style.TEXT_BOX_STYLE_16 if renderer.screen_colors == "standard" else _style.TEXT_BOX_STYLE

    def _inline(self, cell: Cell) -> ANSI:
        return ANSI(page_renderer(get_app().output.get_size().columns, self.color).inline([cell]))

    def _heading(self) -> ANSI:
        output = StringIO()
        page_renderer(get_app().output.get_size().columns, self.color).write(View([Section(self.title)]), output, screen=True)
        return ANSI(output.getvalue().removesuffix("\n"))
