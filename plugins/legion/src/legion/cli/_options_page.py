from collections.abc import Sequence
from functools import partial

from legion.cli._finished_letters_option import FinishedLettersOption
from legion.console import (
    Action,
    Cell,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page


class OptionsPage:
    def __init__(self, options: Sequence[FinishedLettersOption], *, color: bool) -> None:
        self.options = {option.id: option for option in options}
        self.color = color

    def show(self) -> None:
        selected = message = ""
        while True:
            actions = [
                Action(option.id, Cell(option.label, role="hint"), partial(str, option.id), [Cell(option.value(), role="side")], enter="Change", detail_rows=[[Cell(option.hint, role="side")]])
                for option in self.options.values()
            ]
            page = Page(View([Section("Options")], note=message), [ActionGroup(actions)], color=self.color)
            chosen = page.choose(first=False, selected=selected)
            if chosen is None or (selected := chosen()) is None:
                return
            message = self.options[selected].change()
