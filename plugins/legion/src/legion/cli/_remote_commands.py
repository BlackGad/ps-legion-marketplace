from collections.abc import Callable

import click

from legion.cli._command_context import owner_hint, report_lines
from legion.core._exchange_tools import EXCHANGE_TOOLS


@click.group(help="Manage SSH connections for accounts")
def remote() -> None:
    pass


@remote.command("setup", help="Connect this machine to an SSH worker")
@click.argument("alias")
@click.pass_context
def remote_setup(context: click.Context, alias: str) -> None:
    from legion.services.workers._connect import setup

    context.exit(setup(alias))


@remote.command("deploy", help="Prepare or update an SSH worker")
@click.argument("alias")
@click.option("--tool", type=click.Choice(EXCHANGE_TOOLS), multiple=True)
@click.option("--ref", type=click.Choice(["release", "main"]), default="release")
@click.option("--yes", is_flag=True, help="Apply the worker deployment plan.")
@click.option("--approval", hidden=True, help="Apply a specific preview.")
@click.pass_context
def remote_deploy(context: click.Context, alias: str, tool: tuple[str, ...], ref: str, yes: bool, approval: str | None) -> None:
    from legion.services.lifecycle import _worker_deploy

    context.exit(_worker_deploy.remote_deploy(context.meta["session_home"], alias, list(tool), ref, yes=yes, legion=owner_hint(context), approval=approval))


def _report_worker(context: click.Context, change: Callable[[], list[str]]) -> None:
    from legion.core._settings_io import SettingsError
    from legion.services.workers import WorkerError

    report_lines(context, change, (WorkerError, SettingsError, ValueError, OSError))


@remote.command("remove", help="Remove an SSH enrollment from local settings")
@click.argument("alias")
@click.pass_context
def remote_remove(context: click.Context, alias: str) -> None:
    from legion.services.workers import _setup

    _report_worker(context, lambda: _setup.remove(context.meta["session_home"], alias))
