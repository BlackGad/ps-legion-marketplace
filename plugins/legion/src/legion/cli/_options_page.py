from collections.abc import Callable, Sequence
from functools import partial
from pathlib import Path
from typing import Literal

from legion.cli._finished_letters_option import FinishedLettersOption
from legion.cli._page_helpers import choose_option
from legion.cli._tool_option_editor import ToolOptionEditor
from legion.console import (
    Action,
    Cell,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core import _settings_io
from legion.core._member_mode import (
    FULL_ACCESS,
    MEMBER_MODES,
    MODE_HELP,
    MODE_OPTION,
)
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor
from legion.core._tool_options import read_tool_options


_ROLES: list[Literal["overseer", "member"]] = ["member", "overseer"]
_PER_TOOL = "Per tool"
_ACCESS_HELP = {**MODE_HELP, _PER_TOOL: f"Each tool has its own mode. It starts with {FULL_ACCESS}."}


class OptionsPage:
    def __init__(self, home: Path, tools: Sequence[ToolDescriptor], finished_letters: FinishedLettersOption, *, color: bool) -> None:
        self.home = home
        self.tools = tools
        self.finished_letters = finished_letters
        self.color = color
        self.selected = ""

    def show(self) -> None:
        message = ""
        while True:
            page = Page(View([Section("Options")], note=message), self.groups(), color=self.color)
            chosen = page.choose(first=False, selected=self.selected)
            if chosen is None or (message := chosen()) is None:
                return

    def run_row(self, key: str, change: Callable[[], str]) -> str:
        self.selected = key
        return change()

    def groups(self) -> list[ActionGroup[str]]:
        readable = True
        try:
            settings = _settings_io.load_or_empty(self.home, references=False)
        except _settings_io.SettingsError:
            # The rows stay, and a change explains what is wrong with the settings.
            readable = False
            settings = PersonalisationSettings.model_validate_json(_settings_io.EMPTY)
        tools = {tool.id: tool for tool in self.tools}
        found = {role: {tool.id: options for tool in self.tools if (options := read_tool_options(settings, tool, role)) is not None} for role in _ROLES}
        # One width, so the values of all groups stand in one column.
        width = max(map(len, [self.finished_letters.label, *(f"  {option.title}" for by_tool in found.values() for options in by_tool.values() for option in options)])) + 1

        access = settings.member_mode or _PER_TOOL
        access_row = Action(
            "access",
            Cell("Access".ljust(width), role="hint"),
            partial(self.run_row, "access", partial(self.change_access, access)),
            [Cell(access if readable else "unknown", role="side")],
            enter="Change",
            help=f"    {_ACCESS_HELP[access]}" if readable else "",
        )
        groups = [ActionGroup([access_row], "Local members")]
        for role in _ROLES:
            rows: list[Action[str]] = []
            for tool_id, options in found[role].items():
                tool = tools[tool_id]
                name = Cell(tool.title, role="tool", tool_color=tool.account_color, tool_color_16=tool.account_color_16)
                rows.append(Action(f"{role}:{tool.id}", name, None))
                if not options:
                    rows.append(Action(f"{role}:{tool.id}:none", Cell("  No options", role="muted"), None))
                for option in options:
                    key = f"{role}:{tool.id}:{option.name}"
                    if role == "member" and option.name == MODE_OPTION and settings.member_mode is not None:
                        rows.append(Action(key, Cell(f"  {option.title}".ljust(width), role="muted"), None, [Cell(str(option.value), role="muted"), Cell("set for all", role="muted")]))
                        continue
                    editor = ToolOptionEditor(self.home, tool, role, option, color=self.color)
                    rows.append(self.option_row(key, editor, width, readable=readable))
            if rows:
                groups.append(ActionGroup(rows, role.title()))

        letters = self.finished_letters
        run = partial(self.run_row, letters.id, letters.change)
        row = Action(letters.id, Cell(letters.label.ljust(width), role="hint"), run, [Cell(letters.value(), role="side")], enter="Change", help=letters.hint)
        return [*groups, ActionGroup([row], "Letters")]

    def change_access(self, access: str) -> str:
        try:
            _settings_io.load_or_empty(self.home)
            labels = {mode: mode for mode in MEMBER_MODES}
            labels[_PER_TOOL] = f"{_PER_TOOL} (default)"
            chosen = choose_option("Options / Local members / Access", labels, color=self.color, selected=access)
            if chosen is None or chosen == access:
                return ""
            with _settings_io.writer(self.home, require_existing=False):
                settings = _settings_io.load_or_empty(self.home)
                _settings_io.save_locked(self.home, settings.model_copy(update={"member_mode": None if chosen == _PER_TOOL else chosen}))
        except _settings_io.SettingsError as error:
            return str(error)
        return "Counts from the next start."

    def option_row(self, key: str, editor: ToolOptionEditor, width: int, *, readable: bool) -> Action[str]:
        option = editor.option
        value = ("on" if option.value else "off") if option.switch else option.value
        cells = [Cell(str(value) if readable else "unknown", role="low" if option.lost else "side")]
        if option.lost:
            cells.append(Cell("Your earlier choice is gone.", role="low"))
        help_line = f"    {option.help}" if option.help else ""
        return Action(key, Cell(f"  {option.title}".ljust(width), role="hint"), partial(self.run_row, key, editor.change), cells, enter="Change", help=help_line)
