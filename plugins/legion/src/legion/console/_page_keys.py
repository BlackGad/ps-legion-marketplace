from collections.abc import Callable, Sequence

from prompt_toolkit.application import get_app
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import FormattedTextControl, Window

from legion.console import _style
from legion.console._cell import Cell
from legion.console._renderer import Renderer


def caption(keys: str | Sequence[str], label: Cell) -> list[Cell]:
    keys = [keys] if isinstance(keys, str) else keys
    key = "/".join(map(_style.key_label, keys))
    return [Cell(key, role="hint_key"), Cell(" "), label, Cell(_style.SEPARATOR, role="hint_key")]


class PageKeys:
    def __init__(self) -> None:
        self.bindings = KeyBindings()
        self.hints: list[Callable[[], list[Cell]]] = []

    def bind(self, keys: str | Sequence[str], label: str, run: Callable[[KeyPressEvent], None], *, eager: bool = False, hint: bool = True) -> None:
        keys = [keys] if isinstance(keys, str) else keys
        for key in keys:
            self.bindings.add(key, eager=eager)(run)
            if len(key) == 1 and key.isalpha():
                self.bindings.add(key.upper(), eager=eager)(run)
        if hint:
            self.hints.append(lambda: caption(keys, Cell(label, role="hint")))

    def cancel(self) -> None:
        def cancel(event: KeyPressEvent) -> None:
            event.app.exit(exception=KeyboardInterrupt())

        self.bind("c-c", "Cancel", cancel)

    def window(self, color: bool) -> Window:
        def text() -> ANSI:
            runs = [cell for hint in self.hints for cell in hint()]
            return ANSI(Renderer(width=get_app().output.get_size().columns, color=color).inline(runs[:-1]))

        return Window(FormattedTextControl(text), dont_extend_height=True, always_hide_cursor=True)
