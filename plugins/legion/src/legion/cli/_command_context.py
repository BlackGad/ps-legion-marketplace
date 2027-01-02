# What a command reads from its Click context, and the one way it prints report lines.
import os
import sys
from collections.abc import Callable
from typing import TYPE_CHECKING

import click

from legion.core import _home
from legion.core._launch_record import is_member
from legion.core._output import error_line

if TYPE_CHECKING:
    from legion.services.stores import Stores


def select_home(context: click.Context, *, as_json: bool = False, dry_run: bool = False, start: bool = False, repair: bool = True) -> None:
    try:
        selected_home = _home.checked_home(context.meta["explicit_home"])
    except ValueError as error:
        if not as_json:
            raise click.ClickException(str(error)) from None
        from legion.cli._answer import exit_with_error

        exit_with_error(context, str(error))
    home = _home.legion_home(selected_home)
    context.meta["session_home"] = home
    if not repair or dry_run or is_member(os.environ):
        return
    from legion.core._settings_io import repair_home

    notices = repair_home(home)
    if start and sys.stdin.isatty() and sys.stdout.isatty():
        context.meta["repair_notice"] = "\n".join(notices)
    else:
        for line in notices:
            click.echo(line, err=True)


def command_stores(context: click.Context) -> "Stores":
    from legion.services.stores import Stores

    return Stores(context.meta["session_home"])


def owner_hint(context: click.Context) -> str:
    from legion.core._generated import legion_hint

    home = context.meta["session_home"]
    return legion_hint(home, explicit=context.meta["explicit_home"] is not None)


def report_lines(context: click.Context, change: Callable[[], list[str]], errors: tuple[type[Exception], ...], *, as_json: bool = False) -> None:
    try:
        lines = change()
    except errors as error:
        if as_json:
            from legion.cli._answer import exit_with_error

            exit_with_error(context, str(error))
        from legion.core._settings_io import SettingsChoicesError

        click.echo(error_line(str(error), multiline=isinstance(error, SettingsChoicesError)), err=True)
        context.exit(1)
    if as_json:
        from legion.cli._answer import print_answer

        print_answer(list(lines))
        return
    for line in lines:
        click.echo(line)
