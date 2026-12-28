# Small things the pages share.
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial

from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._text import safe_text
from legion.services.post.letters import PostError

CHANNEL_REFRESH = 2.0  # Seconds between two readings of an open channel page.


@dataclass(frozen=True)
class PageStep:
    # How an action left the page that ran it.

    message: str = ""
    selected: str = ""  # Empty keeps the row of the action.
    left: bool = False


def row_of[T](groups: Sequence[ActionGroup[T]], run: Callable[[], object]) -> str:
    # The row of the chosen action, to stand on it again.
    return next(action.id for group in groups for action in group.actions if action.run is run)


def choose_option(title: str, options: dict[str, str], *, color: bool, selected: str = "", help_lines: dict[str, str] | None = None) -> str | None:
    actions = [Action(f"option:{key}", Cell(safe_text(label), role="hint"), partial(str, key), enter="Choose", help=(help_lines or {}).get(key, "")) for key, label in options.items()]
    choice = Page(View([Section(title)]), [ActionGroup(actions)], color=color).choose(first=False, selected=f"option:{selected}")
    return choice() if choice is not None else None


def read_name(title: str, current: str, save: Callable[[str], object], *, missing: str = "Enter a name", color: bool, verbatim: bool = False) -> bool:
    # Ask for a name and save it when it changed. A failed save keeps what was typed in the field.
    def validate(value: str) -> None:
        if not value.strip():
            raise ValueError(missing)
        name = value if verbatim else value.strip()
        if name != current:
            save(name)

    return Page(View([Section(title)]), color=color).read(current, prefill=True, validate=validate) is not None


def show_problem(title: str, message: str, *, color: bool) -> None:
    # One plain line and the way back.
    Page(View([Section(title), Lines([message])]), color=color).choose(first=False)


def attempt(call: Callable[[], object], done: str = "") -> str:
    # Run an owner call. Return what to tell the owner.
    try:
        call()
    except PostError as error:
        return str(error)
    return done
