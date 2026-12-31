import io
import sys
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.output.vt100 import Vt100_Output

from legion import cli as _cli


class _TerminalCapture(io.StringIO):
    _drawn = ""

    def flush(self) -> None:
        super().flush()
        self._drawn = super().getvalue()

    def getvalue(self) -> str:
        return self._drawn


def run(arguments: list[str]) -> int:
    try:
        _cli.main(arguments, prog_name="legion")
    except SystemExit as result:
        # As Python itself exits: no code is 0, a message is 1.
        if result.code is None:
            return 0
        return result.code if isinstance(result.code, int) else 1
    return 0


@contextmanager
def terminal(
    monkeypatch: pytest.MonkeyPatch, keystrokes: str | None = "", answers: str = "", *, columns: int = 100, rows: int = 15, color: bool = False, size: list[int] | None = None
) -> Iterator[io.StringIO]:
    # `size` holds the columns and rows, for a test that changes them while a page is open.
    size = size or [columns, rows]
    # Keep the page's keystrokes separate from answers to plain prompts.
    with monkeypatch.context() as patch, create_pipe_input() as keys:
        stdin = io.StringIO(answers)
        patch.setattr(stdin, "isatty", lambda: True)
        patch.setattr(sys, "stdin", stdin)
        patch.setattr(sys.stdout, "isatty", lambda: True)
        if color:
            patch.delenv("NO_COLOR", raising=False)
        else:
            patch.setenv("NO_COLOR", "1")
        output = _TerminalCapture()
        screen = Vt100_Output(output, lambda: Size(rows=size[1], columns=size[0]), term="xterm", enable_cpr=False, default_color_depth=ColorDepth.TRUE_COLOR if color else None)
        with create_app_session(input=keys, output=screen):
            if keystrokes is not None:
                keys.send_text(keystrokes + "\x03")
            yield output
