"""Scripted keys for the demo's screens, with its own memory: never the memory of the person who plays."""
import os
import re
import tempfile
import threading
import time

os.environ["LEGION_DEMO_HOME"] = tempfile.mkdtemp()

from prompt_toolkit.application import create_app_session  # noqa: E402
from prompt_toolkit.input import create_pipe_input  # noqa: E402
from prompt_toolkit.output import DummyOutput  # noqa: E402

import legion  # noqa: E402
import look  # noqa: E402
import post  # noqa: E402

UP, DOWN, ENTER, ESC = "\x1b[A", "\x1b[B", "\r", "\x1b"
QUIET = 0.03  # seconds without drawing that mean the screen is ready

legion.by_hand = post.by_hand = lambda: True
look.wait = lambda text, seconds: None
look.pause = lambda text: None
look.open_screen = lambda: setattr(look, "_screen_open", True)


class Screen:
    open = False
    changed = 0.0
    closed = 0  # how many screens have closed


def mark(*_) -> None:
    Screen.changed = time.monotonic()


def ask(question, real=look._answer):
    """Back and Exit always have an empty row above them."""
    if isinstance(question, look.TableMenu):
        last = [number for number, value in question.values.items() if value == "back"][0]
        assert last == 0 or not question.lines[last - 1], question.lines
    question.application.after_render += lambda app: (mark(), setattr(Screen, "open", True))
    try:
        return real(question)
    finally:
        Screen.open = False
        Screen.closed += 1
        mark()


look._answer = ask


def press(pipe, keys: str, done: threading.Event) -> None:
    for key in re.findall(r"\x1b\[[AB]|[\x1b\r]|[^\x1b\r]+", keys, re.S):
        while not done.is_set() and not (Screen.open and time.monotonic() - Screen.changed > QUIET):
            time.sleep(0.005)
        mark()
        closed = Screen.closed
        pipe.send_text(key)
        limit = time.monotonic() + 1
        while key == ESC and Screen.closed == closed and time.monotonic() < limit:
            time.sleep(0.005)  # Esc always closes a screen


def play(screen, keys: str, output=None) -> None:
    done = threading.Event()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output or DummyOutput()):
        threading.Thread(target=press, args=(pipe, keys, done), daemon=True).start()
        look.page.clear()
        look._screen_open = True
        try:
            screen()
        except look.Back:
            pass
        finally:
            look._screen_open = False
            done.set()
