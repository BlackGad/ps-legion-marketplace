"""Scripted keys for the demo's screens, with its own memory: never the memory of the person who plays."""
import io
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

scratch = Path(__file__).resolve().parents[3] / ".legion" / "temp"
scratch.mkdir(parents=True, exist_ok=True)
home = tempfile.TemporaryDirectory(prefix="demo-", dir=scratch)
os.environ["LEGION_DEMO_HOME"] = home.name

from prompt_toolkit.application import create_app_session  # noqa: E402
from prompt_toolkit.data_structures import Size  # noqa: E402
from prompt_toolkit.input import create_pipe_input  # noqa: E402
from prompt_toolkit.output import DummyOutput  # noqa: E402
from rich.console import Console  # noqa: E402

import legion  # noqa: E402
import look  # noqa: E402

UP, DOWN, ENTER, ESC = "\x1b[A", "\x1b[B", "\r", "\x1b"
QUIET = 0.03  # seconds without drawing that mean the screen is ready

legion.by_hand = lambda: True
look.wait = lambda text, seconds: None
look.open_screen = lambda: setattr(look, "_screen_open", True)


class Screen:
    open = False
    changed = 0.0
    closed = 0  # how many screens have closed
    question = None
    app = None


def mark(*_) -> None:
    Screen.changed = time.monotonic()


def ask(question, real=look._answer):
    """Back and Exit always have an empty row above them."""
    if isinstance(question, look.TableMenu):
        last = [number for number, value in question.values.items() if value == "back"][0]
        assert last == 0 or not question.lines[last - 1], question.lines
    Screen.question = question
    question.application.after_render += rendered
    try:
        return real(question)
    finally:
        Screen.open = False
        Screen.closed += 1
        mark()


look._answer = ask


def rendered(app) -> None:
    mark()
    Screen.open = True
    Screen.app = app


class Window(DummyOutput):
    def __init__(self, columns=120, rows=45):
        self.size = Size(columns=columns, rows=rows)

    def get_size(self):
        return self.size


def picture(columns):
    page = io.StringIO()
    console = Console(file=page, width=columns, color_system=None, highlight=False)
    for item, options in look.page:
        console.print(item, **options)
    screen = Screen.app.renderer._last_screen
    for number in sorted(screen.data_buffer):
        row = screen.data_buffer[number]
        line = "".join(row[column].char if column in row else " " for column in range(max(row, default=-1) + 1))
        page.write(line.rstrip() + "\n")
    return page.getvalue().strip()


def press_steps(pipe, steps, done, errors, output, pictures) -> None:
    try:
        for step in steps:
            deadline = time.monotonic() + 5
            while not done.is_set() and not (Screen.open and time.monotonic() - Screen.changed > QUIET):
                if time.monotonic() > deadline:
                    raise AssertionError(f"No prompt for {step!r}")
                time.sleep(0.005)
            if done.is_set():
                raise AssertionError(f"Play ended before {step!r}")
            if isinstance(step, tuple):
                label, step = step
                if pictures is not None:
                    pictures[label] = picture(output.get_size().columns)
            question = Screen.question
            mark()
            closed = Screen.closed
            if step.startswith("@"):
                assert isinstance(question, look.TableMenu), (step, question)
                wanted = step[1:]
                values = list(question.values.values())
                assert wanted in values, (wanted, values)
                distance = values.index(wanted) - question.at
                pipe.send_text((DOWN if distance > 0 else UP) * abs(distance) + ENTER)
            elif step.startswith("%"):
                assert isinstance(question, look.TableMenu), step
                key, wanted = step[1:].split(" ", 1)
                distance = list(question.values.values()).index(wanted) - question.at
                pipe.send_text((DOWN if distance > 0 else UP) * abs(distance) + key)
            else:
                pipe.send_text(step)
            deadline = time.monotonic() + 5
            while Screen.closed == closed and not done.is_set():
                if time.monotonic() > deadline:
                    raise AssertionError(f"Prompt did not accept {step!r}\n{picture(output.get_size().columns)}")
                time.sleep(0.005)
    except Exception as error:
        errors.append(error)
        pipe.send_text("\x03")


def run_plays(groups) -> None:
    arguments = sys.argv[1:]
    selected = [arg for arg in arguments if arg in groups]
    if "--pictures" in arguments:
        columns = int(arguments[arguments.index("--pictures") + 1])
        pictures = {}
    else:
        columns, pictures = 120, None
    for name in selected or groups:
        groups[name](Window(columns), pictures)
        print(f"PASS {name}")
    if pictures is not None:
        destination = scratch / f"{Path(sys.argv[0]).stem}-{columns}.json"
        destination.write_text(json.dumps(pictures, ensure_ascii=False, indent=2), encoding="utf-8")


def play(screen, keys, output=None, pictures=None) -> None:
    done, errors = threading.Event(), []
    output = output or Window()
    Screen.question = None
    look.console = Console(file=io.StringIO(), width=output.get_size().columns, color_system=None)
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=output):
        player = threading.Thread(target=press_steps, args=(pipe, keys, done, errors, output, pictures), daemon=True)
        player.start()
        look.page.clear()
        look._screen_open = True
        try:
            screen()
        except look.Back:
            pass
        except look.Cancelled:
            if not errors:
                raise
        finally:
            look._screen_open = False
            done.set()
            player.join(1)
        if errors:
            raise errors[0]
