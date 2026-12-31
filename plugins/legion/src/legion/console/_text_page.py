from collections.abc import Callable

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.filters import Always, Condition
from prompt_toolkit.formatted_text import ANSI, StyleAndTextTuples
from prompt_toolkit.formatted_text.utils import fragment_list_width
from prompt_toolkit.input.typeahead import clear_typeahead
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
from legion.console._page_keys import (
    PageKeys,
    caption,
    page_renderer,
    run_application,
)

_CHOICES = [Cell("Save", role="hint"), Cell("Discard", role="danger"), Cell("Continue editing", role="hint")]


class TextPage:
    def __init__(self, title: str | list[Cell], explanation: str, text: str, *, limit: int | None = None, color: bool = False) -> None:
        self.title = [Cell(title, role=_style.SECTION)] if isinstance(title, str) else title
        self.explanation = explanation
        self.text = text
        self.limit = limit
        self.color = color

    def edit(self, *, save: Callable[[str], None] | None = None) -> str | None:
        area = TextArea(text=self.text)
        area.buffer.cursor_position = len(self.text)
        editor_keys = PageKeys()
        choice_keys = PageKeys()
        selected = 0
        limit_message = ""
        save_message = ""
        interrupted = False

        def finish(event: KeyPressEvent) -> None:
            nonlocal selected, interrupted
            if event.app.is_done:
                return
            if area.text == self.text and not save_message:
                interrupted = event.key_sequence[0].key == "c-c"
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
            nonlocal limit_message, save_message
            if selected == 1:
                event.app.exit()
            elif selected == 2:
                resume(event)
            elif self.limit is not None and len(area.text) > self.limit:
                limit_message = f"Shorten the text to {self.limit} characters before saving."
                resume(event)
            else:
                if save is not None:
                    try:
                        save(area.text)
                    except (ValueError, OSError) as error:
                        save_message = str(error)
                        return
                event.app.exit(result=area.text)

        editor_keys.hints.append(lambda: caption("enter", Cell("New line", role="hint")))
        editor_keys.bind("escape", "Finish", finish)
        editor_keys.bind("c-c", "", finish, hint=False)
        choice_keys.bind(["up", "down"], "Move", move)
        choice_keys.bind("enter", "Choose", choose)
        choice_keys.bind("escape", "Continue editing", resume)
        for keys in (editor_keys, choice_keys):
            # Terminals send Alt+Enter as one Escape-prefixed Enter.
            keys.bindings.add("escape", "enter")(lambda _event: None)
        cancel = PageKeys()
        cancel.cancel()

        choices = Window(
            FormattedTextControl(lambda: self._options(selected), focusable=True),
            wrap_lines=False,
            always_hide_cursor=True,
        )
        status = Window(FormattedTextControl(lambda: self._status(len(area.text), save_message, limit_message)))
        layout = self._layout(area, choices, status, editor_keys, choice_keys)
        app: Application[str | None] = Application(
            layout=layout,
            key_bindings=cancel.bindings,
            style=DynamicStyle(lambda: Style.from_dict({"frame.border": self._border_style()})),
            full_screen=True,
            color_depth=None if self.color else ColorDepth.DEPTH_1_BIT,
            include_default_pygments_style=False,
        )
        app.ttimeoutlen = 0.1
        app.timeoutlen = 0.1
        result = run_application(app)
        if interrupted:
            clear_typeahead(app.input)
        return result

    def _layout(self, area: TextArea, choices: Window, status: Window, editor_keys: PageKeys, choice_keys: PageKeys) -> Layout:
        choosing = Condition(lambda: get_app().layout.has_focus(choices))

        editor_footer = editor_keys.window(self.color)
        choice_footer = choice_keys.window(self.color)
        explanation = Window(FormattedTextControl(lambda: self._inline(Cell("  " + self.explanation, role=_style.NOTE))))

        def rows() -> int:
            return get_app().output.get_size().rows

        def footer() -> Window:
            return choice_footer if choosing() else editor_footer

        def footer_rows() -> int:
            height = self._lines(footer())
            return height if rows() >= (12 if choosing() else height + 1) else 0

        def draft_rows() -> int:
            return rows() - footer_rows() - (min(rows(), 5) if choosing() else 0)

        def heading_rows() -> int:
            return int(draft_rows() >= 2)

        def status_rows() -> int:
            return min(self._lines(status, empty=0), max(0, draft_rows() - heading_rows() - 1))

        def explanation_rows() -> int:
            height = self._lines(explanation)
            free = draft_rows() - heading_rows() - status_rows()
            return height if height <= max(0, free - 3) else 0

        def editor_rows() -> int:
            return draft_rows() - heading_rows() - status_rows() - explanation_rows()

        def space_rows() -> int:
            return int(editor_rows() >= 6)

        def box_rows() -> int:
            return editor_rows() - space_rows()

        area.window.height = lambda: Dimension(min=max(1, min(3, box_rows())))
        area.window.dont_extend_height = Always()
        choices.height = lambda: min(len(_CHOICES), rows())
        editor_footer.height = choice_footer.height = footer_rows
        status.height = status_rows
        explanation.height = explanation_rows
        box = Box(Frame(Box(area, padding=0, padding_left=1, padding_right=1)), padding=0, padding_left=2, padding_right=2)
        editor = ConditionalContainer(
            HSplit(
                [DynamicContainer(lambda: box if box_rows() >= 5 and get_app().output.get_size().columns >= 12 else area)],
                key_bindings=editor_keys.bindings,
            ),
            filter=Condition(lambda: box_rows() > 0),
        )
        menu = HSplit(
            [
                Window(FormattedTextControl(lambda: self._inline(Cell("Save the changes?", role="owner"))), height=lambda: int(rows() >= 4)),
                Window(height=lambda: int(rows() >= 5)),
                choices,
            ],
            key_bindings=choice_keys.bindings,
        )
        return Layout(
            HSplit(
                [
                    Window(FormattedTextControl(self._heading), height=heading_rows),
                    explanation,
                    Window(height=space_rows),
                    editor,
                    status,
                    ConditionalContainer(menu, filter=choosing),
                    DynamicContainer(footer),
                ]
            ),
            focused_element=area,
        )

    @staticmethod
    def _lines(window: Window, *, empty: int = 1) -> int:
        size = get_app().output.get_size()
        content = window.content.create_content(size.columns, size.rows)
        return content.line_count if content.get_line(0) else empty

    def _options(self, selected: int) -> StyleAndTextTuples:
        width = get_app().output.get_size().columns
        renderer = page_renderer(max(width, 2 + max(len(choice.text) for choice in _CHOICES)), self.color)
        surface = _style.selection_background(renderer.screen_colors) if renderer.color else ""
        result: StyleAndTextTuples = []
        for index, choice in enumerate(_CHOICES):
            if index:
                result.append(("", "\n"))
            current = index == selected
            if current:
                result.append(("[SetCursorPosition]", ""))
            pointer = Cell(_style.POINTER if current else "  ", role="owner")
            line = ANSI(renderer.inline([pointer, choice])).__pt_formatted_text__()
            background = surface if current else ""
            result.extend((f"{background} {style}", value) for style, value, *_ in line)
            if background:
                result.append((background, " " * max(0, width - fragment_list_width(line))))
        return result

    def _status(self, length: int, message: str, limit_message: str) -> ANSI:
        cells = []
        if self.limit is not None:
            over_limit = length > self.limit
            cells.append(Cell(f"{length} of {self.limit}", role="danger" if over_limit else _style.NOTE))
            if over_limit and limit_message:
                message = limit_message
        if message:
            if cells:
                cells.append(Cell(_style.SEPARATOR, role=_style.NOTE))
            cells.append(Cell(message, role="danger"))
        return self._inline(*cells)

    def _border_style(self) -> str:
        renderer = page_renderer(get_app().output.get_size().columns, self.color)
        if not renderer.color:
            return ""
        return _style.TEXT_BOX_STYLE_16 if renderer.screen_colors == "standard" else _style.TEXT_BOX_STYLE

    def _inline(self, *cells: Cell) -> ANSI:
        return ANSI(page_renderer(get_app().output.get_size().columns, self.color).inline(list(cells)))

    def _heading(self) -> ANSI:
        width = get_app().output.get_size().columns
        renderer = page_renderer(width, self.color)
        title = renderer.inline(self.title).split("\n", 1)[0]
        free = width - fragment_list_width(ANSI(title).__pt_formatted_text__()) - 1
        rule = renderer.inline([Cell(" " + _style.RULE * free, role="line")]) if free > 0 else ""
        return ANSI(title + rule)
