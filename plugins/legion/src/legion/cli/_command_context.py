# What a command reads from its Click context, and the one way it prints report lines.
from collections.abc import Callable
from typing import TYPE_CHECKING

import click

from legion.core import _home
from legion.core._output import error_line

if TYPE_CHECKING:
    from legion.services.stores import Stores


def select_home(context: click.Context, *, as_json: bool = False) -> None:
    try:
        selected_home = _home.checked_home(context.meta["explicit_home"])
    except ValueError as error:
        if not as_json:
            raise click.ClickException(str(error)) from None
        from legion.cli._answer import exit_with_error

        exit_with_error(context, str(error))
    context.meta["session_home"] = _home.legion_home(selected_home)


def command_stores(context: click.Context) -> "Stores":
    from legion.services.stores import Stores

    return Stores(context.meta["session_home"])


def owner_hint(context: click.Context) -> str:
    from legion.core._generated import owner_shell_literal

    home = context.meta["session_home"]
    if _home.hint_needs_home(home, explicit=context.meta["explicit_home"] is not None):
        return f"legion --home {owner_shell_literal(str(home))}"
    return "legion"


def report_lines(context: click.Context, change: Callable[[], list[str]], errors: tuple[type[Exception], ...], *, as_json: bool = False) -> None:
    try:
        lines = change()
    except errors as error:
        if as_json:
            from legion.cli._answer import exit_with_error

            exit_with_error(context, str(error))
        click.echo(error_line(str(error)), err=True)
        context.exit(1)
    if as_json:
        from legion.cli._answer import print_answer

        print_answer(list(lines))
        return
    for line in lines:
        click.echo(line)
