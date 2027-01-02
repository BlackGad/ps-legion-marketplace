import re
from collections.abc import Callable
from functools import partial
from pathlib import Path

import click

from legion.cli._page_helpers import row_of, show_problem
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
from legion.services.lifecycle._saved_path import saved_path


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
            rows = [
                Action(
                    row.tool.id,
                    Cell(row.tool.title, role="tool", tool_color=row.tool.account_color, tool_color_16=row.tool.account_color_16),
                    partial(self._open, row, settings),
                    [Cell(row.state, role="low" if row.existing_account else None, wrap_below=True)],
                    enter="Open",
                )
                for row in guidance.tools
            ]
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
            return self._shared(row, title)

        def check_name(name: str) -> None:
            with saved_path():
                _accounts.check_new_id(settings, name)
                if tool.has_profile_folder:
                    _accounts.new_folder(self.home, name)

        default = f"{tool.id}-home"
        try:
            check_name(default)
        except (_accounts.AccountError, OSError):
            with saved_path():
                default = _accounts.next_id(self.home, settings, tool.id)

        def suggest(name: str) -> str:
            candidate = re.sub(r"^[^a-z]+|-+$", "", re.sub(r"[^a-z0-9]+", "-", name.lower()))
            try:
                check_name(candidate)
            except (_accounts.AccountError, OSError):
                return default
            return candidate

        def validate(name: str) -> None:
            if not re.fullmatch(NAME_PATTERN, name):
                raise ValueError(f"“{name}” cannot be a name. Use lowercase letters, digits and hyphens. Start with a letter.")
            try:
                check_name(name)
            except (_accounts.AccountError, OSError) as error:
                raise ValueError(str(error)) from error

        page = Page(View([Section(title), Lines(["Name of the account. You choose it. It is only for Legion."])]), color=self.color)
        name = page.read(default, prefill=True, prompt="Name", validate=validate, suggest=suggest)
        if name is None:
            return tool.id
        added: list[str] = []
        try:
            add_account(self.home, tool.id, name, "local", yes=False, source=None, legion=self.command, on_added=added.append, menu=True)
        except (KeyboardInterrupt, click.Abort):
            click.echo("Setup was interrupted.", err=True)
            try:
                recorded = _accounts.find_agent(_settings_io.load_or_empty(self.home, references=False), name)
            except (_settings_io.SettingsError, OSError):
                click.echo("Check Status to see whether the account was added.", err=True)
            else:
                click.echo(f"{name} is registered. Sign in from Status." if recorded else f"{name} was not registered. Review Status before trying again.", err=True)
        if added:
            with saved_path():
                self.run(["account", "signin", added[0]])
        else:
            click.pause("Press any key to return to Status.")
        return ""

    def _shared(self, row: ToolAvailability, title: str) -> str:
        guidance = shared_signin_choices(row.tool, row.existing_account, self.command)
        rows = [
            Action(str(index), Cell(choice.label, role="hint"), partial(self._choice, choice), [Cell(choice.details[-1], role="muted", wrap_below=True)], enter="Open")
            for index, choice in enumerate(guidance.choices)
        ]
        lines = Lines([line for line in (guidance.heading, guidance.footer) if line])
        groups = [ActionGroup(rows)]
        page = Page(View([Section(title), lines]), groups, color=self.color)
        selected = ""
        while choose := page.choose(first=False, selected=selected):
            selected = row_of(groups, choose)
            if (opened_signin := choose()) is not None:
                return "" if opened_signin else row.tool.id
        return row.tool.id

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
