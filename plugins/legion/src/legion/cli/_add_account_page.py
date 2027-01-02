import re
from collections.abc import Callable
from functools import partial
from pathlib import Path

import click

from legion.cli._page_helpers import show_problem
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core import _settings_io
from legion.core._settings_models import NAME_PATTERN, PersonalisationSettings
from legion.services.accounts import _accounts
from legion.services.installation import _tool_install
from legion.services.lifecycle._account_add import add_account
from legion.services.lifecycle._account_guidance import (
    SigninChoice,
    ToolAvailability,
    account_setup_guidance,
    shared_signin_choices,
)


class AddAccountPage:
    def __init__(self, home: Path, command: str, run: Callable[[list[str]], None], *, color: bool) -> None:
        self.home = home
        self.command = command
        self.run = run
        self.color = color

    def show(self) -> None:
        selected = ""
        while True:
            try:
                settings = _settings_io.load_or_empty(self.home)
                guidance = account_setup_guidance(_tool_install.load_tools(), settings=settings)
            except (_settings_io.SettingsError, _tool_install.ToolInstallError, OSError, ValueError) as error:
                show_problem("Add an account", f"{error}\nBack returns to Status.", color=self.color)
                return
            rows = [Action(row.tool.id, Cell(row.tool.title, role="hint"), partial(self._open, row, settings), detail_rows=[[Cell(row.state, role="muted")]], enter="Open") for row in guidance.tools]
            intro = "Choose a tool." if rows else "No tools are available. Go back to Status to check Legion."
            page = Page(View([Section("Add an account"), Lines([guidance.intro, intro])]), [ActionGroup(rows)], color=self.color)
            choose = page.choose(first=False, selected=selected)
            if choose is None:
                return
            selected = choose() or ""
            if not selected:
                return

    def _open(self, row: ToolAvailability, settings: PersonalisationSettings) -> str:
        tool = row.tool
        title = f"Add an account / {tool.title}"
        if row.existing_account:
            guidance = shared_signin_choices(tool, row.existing_account, self.command)
            rows = [
                Action(str(index), Cell(choice.label, mark="bullet", role="hint"), partial(self._choice, choice), enter="Open", help=choice.details[-1])
                for index, choice in enumerate(guidance.choices)
            ]
            lines = Lines([guidance.heading, guidance.footer, "What you can do:"])
            page = Page(View([Section(title), lines]), [ActionGroup(rows)], color=self.color)
            while choose := page.choose(first=False):
                if (opened_signin := choose()) is not None:
                    return "" if opened_signin else tool.id
            return tool.id

        default = f"{tool.id}-home"
        try:
            _accounts.check_new_id(settings, default)
        except _accounts.AccountError:
            default = _accounts.next_id(self.home, settings, tool.id)

        def validate(name: str) -> None:
            if not re.fullmatch(NAME_PATTERN, name):
                suggestion = re.sub(r"^[^a-z]+|-+$", "", re.sub(r"[^a-z0-9]+", "-", name.lower())) or default
                raise ValueError(f"“{name}” cannot be a name. Use lowercase letters, digits and hyphens. Start with a letter. Try {suggestion}.")

        page = Page(View([Section(title), Lines(["Name of the account. You choose it. It is only for Legion."])]), color=self.color)
        name = page.read(default, prefill=True, prompt="Name", validate=validate)
        if name is None:
            return tool.id
        added: list[str] = []
        add_account(self.home, tool.id, name, "local", yes=False, source=None, legion=self.command, on_added=added.append)
        if added:
            self.run(["account", "signin", added[0]])
        else:
            click.pause("Press any key to return to Status.")
        return ""

    def _choice(self, choice: SigninChoice) -> bool | None:
        if not choice.command:
            return False
        if "--switch" in choice.signin_args:
            self.run(choice.signin_args)
            return True
        view = View([Section(choice.label), Lines([*choice.details, choice.command])])
        rows = [Action("signin", Cell("Open sign-in", role="hint"), partial(self.run, choice.signin_args), enter="Open")] if choice.signin_args else []
        choose = Page(view, [ActionGroup(rows)], color=self.color).choose(first=False)
        if choose is None:
            return None
        choose()
        return True
