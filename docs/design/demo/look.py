"""How everything looks. No rules here."""
import json
import os
import ntpath
import re
import sys
import unicodedata
import time
from functools import cached_property
from pathlib import PureWindowsPath

import click
import questionary
from prompt_toolkit.filters import Condition
from prompt_toolkit.completion import WordCompleter
from prompt_toolkit.key_binding.key_processor import KeyPress
from prompt_toolkit.keys import Keys
from prompt_toolkit.application import Application, get_app, get_app_session
from prompt_toolkit.key_binding import KeyBindings, merge_key_bindings
from prompt_toolkit.data_structures import Point
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.layout import FormattedTextControl, HSplit, Layout, Window
from rich.cells import cell_len
from rich.console import Console
from rich.markup import escape
from rich.text import Text
from rich.panel import Panel
from rich.rule import Rule as Line
from rich.table import Table

from state import Place, State

try:
    import msvcrt
except ImportError:
    msvcrt = None

for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8")
console = Console(highlight=False, legacy_windows=False)
no_color = False
STYLE = questionary.Style([("qmark", "fg:#af87ff bold"), ("question", "bold"), ("pointer", "fg:#af87ff bold"), ("highlighted", "fg:#af87ff bold"), ("selected", "noreverse"), ("ticked", "fg:#5fd787"), ("guardian", "fg:#5fd7ff bold"), ("channel", "fg:#ffaf5f"), ("section", "fg:#af87ff bold"), ("line", "fg:#585858"), ("heading", "fg:#dadada italic underline"), ("add", "fg:#5fd787 bold"), ("command", "fg:#a8a8a8 italic"), ("account", "fg:#87d7af"), ("repo", "fg:#ff87ff"), ("current", "bg:#1c3a5e"), ("warning", "fg:#d7af00"), ("danger", "fg:#ff5f5f bold"), ("answer", "fg:#5fd787"), ("instruction", "fg:#808080")])


page: list = []  # everything on our own screen, so a step back can redraw it
_screen_open = False


def show(item="", **options) -> None:
    page.append((item, options))
    console.print(item, **options)


def rewind(length: int) -> None:
    """Forget what was shown after this point and draw the page again."""
    if not _screen_open:
        return
    del page[length:]
    console.file.write("\x1b[2J\x1b[H")
    for item, options in page:
        console.print(item, **options)


def open_screen() -> None:
    global _screen_open
    console.file.write("\x1b[?1049h\x1b[2J\x1b[H")
    console.file.flush()
    _screen_open = True


def close_screen() -> bool:
    """Give the terminal back as it was. True when our screen was open."""
    global _screen_open
    was_open, _screen_open = _screen_open, False
    if was_open:
        console.file.write("\x1b[?1049l")
        console.file.flush()
    return was_open


class Cancelled(Exception):
    pass


class Back(Exception):
    """Esc or "← Back": go to the previous question."""


def _answer(question):
    keys = KeyBindings()

    @keys.add("escape", eager=True)
    def _(event) -> None:
        event.app.exit(exception=Back())

    app = question.application
    if no_color or 'NO_COLOR' in os.environ:
        app._color_depth = ColorDepth.DEPTH_1_BIT

    @keys.add("enter", eager=True, filter=Condition(lambda: bool(app.current_buffer.complete_state)))
    def _(event) -> None:
        """Enter accepts the path at once, also while suggestions are open."""
        event.current_buffer.complete_state = None
        event.key_processor.feed(KeyPress(Keys.ControlM), first=True)

    app.erase_when_done = True
    app.key_bindings = merge_key_bindings([app.key_bindings, keys])
    app.ttimeoutlen = app.timeoutlen = 0.05
    try:
        answer = question.unsafe_ask()
    except KeyboardInterrupt:
        raise Cancelled from None
    return answer


class TableMenu:
    """Titled tables whose rows can be picked with the arrows and Enter."""

    def __init__(self) -> None:
        self.lines: list[list] = []  # what is drawn, one list of (style, text) per line
        self.values: dict[int, str] = {}  # line number -> what picking it returns
        self.hints: dict[str, dict[str, str]] = {}  # row value -> key -> what it does
        self.at = 0

    @cached_property
    def application(self) -> Application:
        keys = KeyBindings()
        keys.add("up")(lambda event: self.move(-1))
        keys.add("down")(lambda event: self.move(1))
        keys.add("enter")(self.press)
        keys.add("space")(self.press)
        for key in "arpx":
            keys.add(key)(self.letter)
            keys.add(key.upper())(self.letter)
        keys.add("c-c")(lambda event: event.app.exit(exception=KeyboardInterrupt()))
        return Application(Layout(self.body()), key_bindings=keys, style=STYLE)

    def body(self) -> HSplit:
        """The menu scrolls to the selected row when it is taller than the screen; the keys line below stays."""
        here = lambda: Point(0, list(self.values)[self.at])
        self.window = Window(FormattedTextControl(self.draw, show_cursor=False, get_cursor_position=here), dont_extend_height=True, wrap_lines=True)
        return HSplit([self.window, Window(FormattedTextControl(lambda: [("", "\n"), *self.keys_line()]), height=3, dont_extend_height=True)])

    def keys_line(self) -> list:
        parts = [("", "     ")]
        for key, does in self.hints.get(self.picked(), {}).items():
            parts += [("class:heading", key.upper() if len(key) == 1 else key), ("class:danger" if key == "x" else "class:instruction", f" {does}     ")]
        return parts

    def move(self, step: int) -> None:
        self.at = (self.at + step) % len(self.values)

    def picked(self) -> str:
        return list(self.values.values())[self.at]

    def picked_last(self) -> str:
        return list(self.values.values())[-1]

    def press(self, event) -> None:
        event.app.exit(result=self.picked())

    def title(self, text: str, hint: str = "") -> None:
        self.lines.append([("class:section", f"{clean(text)} "), ("class:instruction", hint), ("class:line", "─" * 200)])

    def row_keys(self, value: str, keys: dict[str, str]) -> None:
        """What keys do while this row is selected. A letter returns "letter value"."""
        self.hints[value] = keys

    def letter(self, event) -> None:
        key = event.data.lower()
        if key in self.hints.get(self.picked(), {}):
            event.app.exit(result=f"{key} {self.picked()}")

    def row(self, value: str, parts: list) -> None:
        self.values[len(self.lines)] = value
        self.lines.append(parts)

    def table(self, title: str, headings: list[str], rows: dict[str, list[list]], columns: int | None = None) -> None:
        self.title(title)
        if not rows:
            self.lines.append([("class:instruction", "     None yet")])
            return
        columns = columns or get_app_session().output.get_size().columns
        cells = [[[("class:heading", text)] for text in headings], *rows.values()]
        def size(field):
            return sum(cell_len(clean(text)) for _, text in field)
        widths = [max(size(row[n]) for row in cells) for n in range(len(headings))]
        if sum(widths) + 3 * (len(widths) - 1) + 5 >= columns:
            for key, row in rows.items():
                fields = [[("class:heading", f"{heading}  " if heading else ""), *field]
                          for heading, field in zip(headings, row, strict=True) if size(field)]
                if fields:
                    self.row(key, fields[0])
                    self.lines.extend([[("", "       "), *parts] for parts in fields[1:]])
                    self.lines.append([])
            return
        for value, row in zip([None, *rows], cells, strict=True):
            parts = []
            for field, width in zip(row, widths, strict=True):
                parts += [*field, ("", " " * (width - size(field) + 3))]
            parts.pop()
            if value is None:
                self.lines.append([("", "     "), *parts])
            else:
                self.row(value, parts)

    def draw(self) -> list:
        width = get_app().output.get_size().columns - 1
        current = list(self.values)[self.at]
        drawn = []
        for number, parts in enumerate(self.lines):
            here = number == current
            if number in self.values:
                parts = [("class:pointer", "   ❯ " if here else "     "), *parts]
            parts = fit(parts, width)
            left = max(0, width - sum(cell_len(text) for _, text in parts))
            for style, text in parts:
                drawn.append((f"{style} class:current" if here else style, text))
            drawn.append(("class:current" if here else "", " " * left + "\n"))
        return drawn

    def unsafe_ask(self) -> str:
        return self.application.run()


def choose(text: str, options: dict[str, str], default: str | None = None, back: str = "← Back", names: str = "bold", keys: dict[str, str] | None = None) -> str:
    """Options may be "name   note". `names` is the colour of the names; "+ ..." is an action, "! ..." a dangerous one."""
    menu = TableMenu()
    menu.lines.append([])
    menu.title(text)
    items = {value: label.split("   ", 1) for value, label in options.items()}
    width = max((len(label[0]) for label in items.values() if len(label) > 1), default=0)
    for value, (name, *note) in items.items():
        style = {"+ ": "class:add", "! ": "class:danger", "~ ": "class:command"}.get(name[:2], names)
        if style != names and menu.values and options[menu.picked_last()][:2] != name[:2]:
            menu.lines.append([])
        if keys and style == names:
            menu.row_keys(value, keys)
        name = name.removeprefix("! ").removeprefix("~ ")
        if note and width + 9 + cell_len(note[0]) >= get_app_session().output.get_size().columns:
            menu.row(value, [(style, name)])
            menu.lines.append([("class:instruction", f"       {note[0].strip()}")])
        else:
            menu.row(value, [(style, name.ljust(width) if note else name),
                             *[("class:instruction", f"   {part.strip()}") for part in note]])
    menu.lines.append([])
    menu.row("back", [("class:command", back)])
    menu.at = [*options].index(default) if default else 0
    answer = _answer(menu)
    if answer == "back":
        raise Back
    return answer


def walk(*steps) -> None:
    """Ask questions in order, each on a clean page. Back returns to the last one that was really asked."""
    asked, number, start = [], 0, len(page)
    while number < len(steps):
        rewind(start)
        try:
            if steps[number]() != "skipped":
                asked.append(number)
            number += 1
        except Back:
            if not asked:
                raise
            number = asked.pop()


def wait(text: str, seconds: float) -> None:
    """A spinner. Esc goes back, where the terminal lets us listen for it."""
    end = time.monotonic() + seconds
    try:
        with console.status(text, spinner="dots", spinner_style="medium_purple1"):
            while time.monotonic() < end:
                if msvcrt and msvcrt.kbhit() and msvcrt.getwch() == "\x1b":
                    raise Back
                time.sleep(0.05)
    except KeyboardInterrupt:
        raise Cancelled from None


class TickList(TableMenu):
    """A checkbox list. Enter or Space ticks a line; Continue finishes."""

    def __init__(self, text: str, options: dict[str, str], ticked: list[str], more: str = "") -> None:
        super().__init__()
        self.more = more  # a line that leaves the list with "+" added to the answer
        self.text, self.options, self.ticked = text, options, [name for name in options if name in ticked]
        self.fill()
        self.at = list(self.values.values()).index("continue")

    def fill(self) -> None:
        self.lines, self.values = [[]], {}
        self.title(self.text)
        for name, label in self.options.items():
            on = name in self.ticked
            self.row(name, [("class:ticked" if on else "class:instruction", "[x] " if on else "[ ] "), ("bold" if on else "", label)])
        self.lines.append([])
        if self.more:
            self.row("+", [("class:add", self.more)])
        self.row("continue", [("class:add", "Continue")])
        self.lines.append([])
        self.row("back", [("class:command", "← Back")])

    def press(self, event) -> None:
        name = self.picked()
        if name == "back":
            event.app.exit(exception=Back())
        elif name in ("continue", "+"):
            event.app.exit(result=[item for item in self.options if item in self.ticked] + (["+"] if name == "+" else []))
        else:
            self.ticked.remove(name) if name in self.ticked else self.ticked.append(name)
            self.fill()


def tick(text: str, options: dict[str, str], ticked: list[str], more: str = "") -> list[str]:
    return _answer(TickList(text, options, ticked, more))


def yes(text: str, default: bool = True) -> bool:
    return _answer(questionary.confirm(clean(text), default=default, qmark="◆", style=STYLE))


def write(text: str, default: str = "", check=None) -> str:
    return _answer(questionary.text(clean(text), default=clean(default), validate=check, qmark="◆", style=STYLE)).strip()


def secret(text: str) -> None:
    _answer(questionary.password(text, qmark="◆", style=STYLE, validate=lambda value: bool(value.strip()) or "Enter any invented text."))


DEMO_REPOS = [r"X:\demo\shop", r"X:\demo\blog"]
DEMO_FOLDERS = [*DEMO_REPOS, r"X:\demo\shop\src"]


def folder(text: str, default: str = "", empty: bool = False) -> str:
    """An absolute folder on this computer, or nothing where that is allowed."""

    def check(value: str):
        value = value.strip()
        if not value.strip():
            return empty or "Enter the path of the repository."
        if ntpath.normcase(value) in map(ntpath.normcase, DEMO_FOLDERS):
            return True
        if not ntpath.isabs(value):
            return r"Enter the whole path, like X:\demo\shop."
        return "That folder is not in the demo."

    value = _answer(questionary.text(text, default=default, completer=WordCompleter(DEMO_FOLDERS, ignore_case=True, sentence=True),
                                    complete_while_typing=False, validate=check, qmark="◆", style=STYLE)).strip()
    for folder in DEMO_FOLDERS:
        if ntpath.normcase(folder) == ntpath.normcase(value):
            repo = ntpath.join(r"X:\demo", PureWindowsPath(folder).parts[2])
            quiet(f"Repository: {repo}")
            if value != repo and not yes(f"Use {repo}?", default=True):
                raise Back
            return repo
    return ""


def good(text: str) -> None:
    show(Text.assemble(('✓ ', 'green'), clean(text)))


def bad(text: str) -> None:
    show(Text.assemble(('✗ ', 'red'), clean(text)))


def quiet(text: str) -> None:
    show(Text('\n'.join(clean(line) for line in text.split('\n')), style='bright_black'))


def box(body, title: str, color: str = "grey50") -> None:
    show(Panel(body, title=f"[bold]{title}[/]", title_align="left", border_style=color, padding=(1, 2), expand=False))


def header(name: str = "Legion Post") -> None:
    show()
    show(Line(f"[bold medium_purple1]{name}[/]  [black on yellow] DEMO [/] [bright_black]nothing is real · Esc = back · Ctrl+C = stop[/]", style="medium_purple1", align="left"))
    show()


def steps(items: list[str], title: str) -> None:
    grid = Table.grid(padding=(0, 1))
    for number, item in enumerate(items, 1):
        grid.add_row(f"[bold]{number}.[/]", item)
    box(grid, title)


Parts = list[tuple[str, str]]  # (kind, text): one description, drawn by both libraries
COLORS = {"guardian": "bold sky_blue1", "repo": "orchid1", "channel": "sandy_brown", "danger": "bold red", "warning": "yellow", "quiet": "bright_black", "": "default"}


def short(repo: str) -> str:
    return PureWindowsPath(repo).name


def used_for(place: Place) -> Parts:
    """What a topic is used for, in one phrase."""
    about: Parts = [("quiet", " about "), ("repo", ", ".join(short(repo) for repo in place.repos))] if place.repos else []
    if place.purpose == "talk":
        parts: Parts = [("quiet", "talk with "), ("guardian", place.guardians[0]), *about]
        parts += [("quiet", ", you can give "), ("danger", "orders")] if place.orders else []
    elif place.purpose == "follow":
        parts = [("quiet", "follow "), ("guardian", ", ".join(place.guardians))] if place.guardians else [("quiet", "follow "), ("", "everyone")]
        parts += about + ([("quiet", ": "), ("", place.send)] if place.send else [])
    elif place.purpose == "mail":
        parts = [("quiet", "leave messages for "), ("repo", short(place.repos[0]))]
    else:
        return [("quiet", "not used yet")]
    return parts + ([("warning", "   waits for your yes")] if place.waiting else [])


def rich(parts: Parts) -> str:
    return "".join(f"[{COLORS[kind]}]{escape(clean(text))}[/]" for kind, text in parts)


def cell(parts: Parts) -> list:
    classes = {"": "", "quiet": "class:instruction"}
    return [(classes.get(kind, f"class:{kind}"), text) for kind, text in parts]


def place_name(state: State, place: Place) -> str:
    return f"“{place.topic}”" if place.topic else "main" if len(state.of(place.address)) > 1 else "all messages"


def channel_view(state: State, interactive: bool = False, leave: str = "Exit") -> TableMenu:
    """Channels with their topics below them: pick any line."""
    menu, quiet = TableMenu(), "class:instruction"
    menu.title("Channels")
    width = max([len("Topic"), *(len(place_name(state, place)) for place in state.places)]) + 3
    menu.lines.append([("", " " * 8), ("class:heading", "Topic"), ("", " " * (width - 5)), ("class:heading", "Used for")])
    for address in state.pairs:
        channel, own = state.channel(address), state.of(address)
        menu.row(f"channel {address}", [("class:channel bold", address), (quiet, f"   {channel.name}")])
        for number, place in enumerate(own, 1):
            last = number == len(own) and not channel.topics
            menu.row(f"place {place.id}", [("class:line", "└─ " if last else "├─ "), ("", place_name(state, place).ljust(width)), *cell(used_for(place))])
        if channel.topics and interactive:
            menu.row(f"topic {address}", [("class:line", "└─ "), ("class:add", "+ Add a topic")])
        menu.lines.append([])
    if not state.pairs:
        menu.lines.append([(quiet, "No channels yet. Open Channels to connect one.")])
    if not interactive:
        return menu
    menu.row("new-channel", [("class:add", "+ New channel")])
    menu.lines.append([])
    menu.row("try", [("class:command", "Check who gets a message…")])
    menu.lines.append([])
    menu.row("back", [("class:command", leave)])
    return menu


def home(state: State, leave: str) -> str:
    answer = _answer(channel_view(state, True, leave))
    if answer == "back":
        raise Back
    return answer


ACCOUNT_CONTINUATION = "Continue on another account"
SESSION_KEYS = {"Enter": "continue", "a": "continue on another account", "r": "rename", "p": "pin or unpin", "x": "delete"}


SESSION_HEADINGS = ["ID", "Guardian", "Working on", "Account", "Last activity", ""]


def start_home(rows: dict[str, list[list]], places: dict[str, tuple[str, str, str]], selected: str | None = None, hidden: int = 0) -> str:
    """The first screen of `legion`: a new session, or one of the recent ones."""
    menu = TableMenu()
    for value in rows:
        menu.row_keys(value, SESSION_KEYS)
    menu.row("new", [("class:add", "+ New session")])
    if rows:
        menu.row("continue-account", [("bold", ACCOUNT_CONTINUATION)])
    menu.lines.append([])
    if rows:
        menu.table("Continue", SESSION_HEADINGS, rows)
        menu.lines.append([])
        if hidden:
            menu.row("all", [("class:command", f"Show all {len(rows) + hidden} sessions…")])
        menu.lines.append([])
    menu.title("Legion")
    width = max(len(name) for name, _, _ in places.values())
    for value, (name, note, style) in places.items():
        if value == "chat":
            menu.lines.append([])
            menu.title("Only in this demo")
        menu.row(value, [("bold", name.ljust(width)), (style, f"   {note}")])
    menu.lines.append([])
    menu.row("back", [("class:command", "Exit")])
    if selected in menu.values.values():
        menu.at = list(menu.values.values()).index(selected)
    return _answer(menu)


def account_sessions(rows: dict[str, list[list]], selected: str | None = None) -> str:
    menu = TableMenu()
    menu.title(ACCOUNT_CONTINUATION)
    menu.lines.append([])
    menu.table("Sessions", SESSION_HEADINGS, rows)
    for value in rows:
        menu.row_keys(value, {"Enter": "Choose account", "a": "continue on another account"})
    menu.lines.append([])
    menu.row("back", [("class:command", "← Back")])
    if selected in menu.values.values():
        menu.at = list(menu.values.values()).index(selected)
    answer = _answer(menu)
    if answer == "back":
        raise Back
    return answer.removeprefix("a ")


def setting(name: str, value: str, empty: str = "not set") -> list[Parts]:
    return [[("", name)], [("", value)] if value else [("quiet", empty)]]


def guardian_home(name: str, about: dict[str, list[Parts]], duties: list[str], selected: str | None = None) -> str:
    """One Guardian: itself and its duties. Every line can be picked."""
    menu = TableMenu()
    menu.lines.append([("", "Guardian "), ("class:guardian", name), ("", " "), ("class:line", "─" * 200)])
    width = max(len(label[0][1]) for label, _ in about.values()) + 3
    for key, (label, value) in about.items():
        menu.row(key, [("class:instruction", label[0][1].ljust(width)), *cell(value)])
    menu.lines.append([])
    menu.row("remove", [("class:danger", "Remove this Guardian")])
    menu.lines.append([])
    menu.title("Duties")
    for duty in duties:
        menu.row(f"duty {duty}", [("bold", duty)])
    menu.lines.append([])
    menu.row("add-duty", [("class:add", "+ New duty")])
    menu.lines.append([])
    menu.row("back", [("class:command", "← Back")])
    for duty in duties:
        menu.row_keys(f"duty {duty}", {"r": "modify", "x": "delete"})
    if selected in menu.values.values():
        menu.at = list(menu.values.values()).index(selected)
    answer = _answer(menu)
    if answer == "back":
        raise Back
    return answer


def settings(title: Parts, rows: dict[str, list[Parts]], actions: dict[str, str], selected: str | None = None) -> str:
    """A settings page: name on the left, value on the right. Pick a line to change its value."""
    menu = TableMenu()
    menu.lines.append([*cell(title), ("", " "), ("class:line", "─" * 200)])
    width = max((len(name[0][1]) for name, _ in rows.values()), default=0)
    for key, (name, value) in rows.items():
        menu.row(key, [("class:instruction", name[0][1].ljust(width + 3)), *cell(value)])
    menu.lines.append([])
    for key, text in actions.items():
        danger = text.startswith("! ")
        if danger and menu.picked_last() in actions:
            menu.lines.append([])
        style = "class:danger" if danger else "class:add" if text.startswith("+ ") else "class:command"
        menu.row(key, [(style, text.removeprefix("! "))])
    if actions:
        menu.lines.append([])
    menu.row("back", [("class:command", "← Back")])
    if selected in menu.values.values():
        menu.at = list(menu.values.values()).index(selected)
    answer = _answer(menu)
    if answer == "back":
        raise Back
    return answer


def picture(state: State) -> None:
    show(view_text(channel_view(state), console.width))


def clean(value: str) -> str:
    return "".join(" " if unicodedata.category(char) in ("Cc", "Cf") else char for char in value)


def fit(parts: list, width: int) -> list:
    return [(style, clean(text)) if style != "class:line" or not text.startswith("────")
            else (style, "─" * min(len(text), max(0, width - sum(cell_len(clean(value)) for kind, value in parts if kind != "class:line"))))
            for style, text in parts]


def view_text(menu: TableMenu, columns: int, color: bool = False) -> Text:
    result = Text()
    styles = {**COLORS, "section": "bold medium_purple1", "heading": "italic underline",
              "instruction": "bright_black", "account": "dark_sea_green2", "line": "grey50"}
    for number, parts in enumerate(menu.lines):
        if number in menu.values:
            result.append("     ")
        for style, value in fit(parts, columns):
            style = style.removeprefix("class:")
            result.append(value, styles.get(style, "") if color else "")
        result.append("\n")
    return result


def view_options(command):
    command = click.option("--json", "as_json", is_flag=True)(command)
    command = click.option("--no-color", is_flag=True)(command)
    return click.option("--width", type=click.IntRange(min=16))(command)


def answer(data, error=None) -> None:
    click.echo(json.dumps({"ok": error is None, "data": data, "warnings": [], "error": error}, ensure_ascii=False))


def print_view(data, draw, as_json: bool, without_color: bool, width: int | None) -> None:
    if as_json:
        return answer(data)
    terminal = sys.stdout.isatty()
    color = terminal and not (without_color or no_color) and "NO_COLOR" not in os.environ
    columns = width or (console.width if terminal else 4096)
    output = Console(file=sys.stdout, width=columns, color_system="auto" if color else None, highlight=False)
    view = draw(columns)
    if isinstance(view, TableMenu):
        view = view_text(view, columns, color)
    output.print(view, end="" if isinstance(view, Text) and view.plain.endswith("\n") else "\n", markup=False)


def pause(text: str) -> None:
    """Let the result be read. Esc counts as any key."""
    show()
    try:
        _answer(questionary.press_any_key_to_continue(text, style=STYLE))
    except Back:
        pass
