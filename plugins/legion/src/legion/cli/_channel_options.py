from collections.abc import Callable, Collection, Mapping
from functools import partial

from legion.cli._page_helpers import PageStep, choose_option
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._page import Page
from legion.reports._channel_view import field
from legion.services.post.channels import Kind


def option_rows(kind: Kind, values: Mapping[str, str], hidden: Collection[str], edit: Callable[[str], PageStep]) -> list[Action[PageStep]]:
    rows = []
    for key, option in kind.fields.items():
        required = key in kind.required
        saved = key in hidden if option.write_only else bool(values.get(key))
        shown = values.get(key) or ("" if required else option.default)
        if option.write_only:
            shown = "••••••••••••" if saved else ""
        display = Cell(shown or ("required" if required else "none"), role=None if saved else "muted", below=[Cell(option.description, role="muted")], wrap_below=True)
        rows.append(Action(f"option:{key}", field(option.title), partial(edit, key), [display], enter="Change"))
    return rows


def read_option(kind: Kind, key: str, current: str, *, color: bool) -> str | None:
    option = kind.fields[key]
    required = key in kind.required
    if option.enum:
        choices = {str(index): value for index, value in enumerate(option.enum)}
        if not required:
            choices[""] = "Clear"
        selected = next((index for index, value in choices.items() if value == (current or option.default)), "") if not option.write_only else ""
        picked = choose_option(option.title, choices, color=color, selected=selected)
        if picked is None:
            return None
        value = choices[picked] if picked else ""
        option.check(value, required=required)
        return value
    return Page(View([Section(option.title), Lines([Cell(option.description, role="muted")])]), color=color).read(
        "" if option.write_only else current,
        prefill=True,
        secret=option.write_only,
        validate=lambda value: option.check(value, required=required),
    )
