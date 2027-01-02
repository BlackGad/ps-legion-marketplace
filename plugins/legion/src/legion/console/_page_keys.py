import sys
from asyncio import AbstractEventLoop, Runner
from collections.abc import Callable, Sequence
from typing import Any

from prompt_toolkit.application import Application, get_app
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.input.typeahead import clear_typeahead, get_typeahead, store_typeahead
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import FormattedTextControl, Layout, Window
from prompt_toolkit.output import ColorDepth

from legion.console import _style
from legion.console._cell import Cell
from legion.console._renderer import Renderer, ScreenColors


def page_renderer(width: int, color: bool) -> Renderer:
    depth = get_app().color_depth
    colors: ScreenColors = "standard"
    if depth == ColorDepth.TRUE_COLOR:
        colors = "truecolor"
    elif depth == ColorDepth.DEPTH_8_BIT:
        colors = "256"
    return Renderer(width=width, color=color and depth != ColorDepth.DEPTH_1_BIT, screen_colors=colors)


def run_page[R](layout: Layout, keys: "PageKeys", *, color: bool, after_render: Callable[[Application[R]], None] | None = None, start: Callable[[], None] | None = None) -> R:
    app: Application[R] = Application(
        layout=layout,
        key_bindings=keys.bindings,
        full_screen=True,
        color_depth=None if color else ColorDepth.DEPTH_1_BIT,
        include_default_pygments_style=False,
        after_render=after_render,
    )
    app.ttimeoutlen = 0.1
    return run_application(app, start)


def _windows_page_shutdown_error(loop: AbstractEventLoop, context: dict[str, Any]) -> None:
    error = context.get("exception")
    if isinstance(error, RuntimeError) and error.args == ("Executor shutdown has been called",) and error.__context__ is None:
        trace = error.__traceback__
        if trace and (callback := trace.tb_next) and callback.tb_next:
            frame = callback.tb_frame
            if (
                frame.f_globals.get("__name__") == "prompt_toolkit.input.win32"
                and frame.f_code.co_qualname == "_Win32Handles.add_win32_handle.<locals>.ready"
                and callback.tb_next.tb_frame.f_globals.get("__name__") == "prompt_toolkit.eventloop.utils"
            ):
                return
    loop.default_exception_handler(context)


def _run_windows_page[R](app: Application[R], start: Callable[[], None] | None) -> R:
    with Runner() as runner:
        # Detach can leave a queued callback that rearms the stopped Win32 input waiter.
        runner.get_loop().set_exception_handler(_windows_page_shutdown_error)
        try:
            return runner.run(app.run_async(pre_run=start))
        except (Exception, KeyboardInterrupt) as error:
            failure = error
    # Let shutdown callbacks run outside the page's exception context.
    raise failure


def run_application[R](app: Application[R], start: Callable[[], None] | None = None) -> R:
    try:
        result = _run_windows_page(app, start) if sys.platform == "win32" else app.run(pre_run=start)
    except BaseException:
        # An interrupted or failed page must not leave keys for the next prompt.
        clear_typeahead(app.input)
        app.input.flush_keys()
        raise
    # Keep the keys still being matched, the saved queue, and the parser's pending keys in order.
    store_typeahead(app.input, app.key_processor.key_buffer + get_typeahead(app.input) + app.input.flush_keys())
    return result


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

        self.bind("c-c", "", cancel, hint=False)

    def window(self, color: bool) -> Window:
        def text() -> ANSI:
            runs = [cell for hint in self.hints for cell in hint()]
            size = get_app().output.get_size()
            renderer = page_renderer(size.columns, color)
            rule = renderer.rule() + "\n" if size.rows >= 8 else ""
            return ANSI(rule + renderer.inline(runs[:-1]))

        return Window(FormattedTextControl(text), dont_extend_height=True, always_hide_cursor=True)
