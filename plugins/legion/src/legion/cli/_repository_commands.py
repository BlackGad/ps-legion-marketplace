import os
from contextlib import suppress
from pathlib import Path
from typing import Literal, Optional

import click

from legion.cli._command_context import command_stores, report_lines
from legion.core import _home


_repo_option = click.option("--repo", type=click.Path(path_type=Path), default=None, help="the repository (default: current folder)")


@click.command("dismiss", hidden=True, help="Release this repository from the legion and remove what setup added.")
@click.option("--yes", is_flag=True, help="Apply without asking.")
@click.pass_context
def dismiss(context: click.Context, yes: bool) -> None:
    stores = command_stores(context)
    from legion.services.guardians._guardian_caller import GuardianCaller
    from legion.services.repository import _dismiss
    from legion.services.repository._repository import RepositoryError

    try:
        caller = None
        with suppress(ValueError):
            caller = GuardianCaller(stores.sessions, os.environ).find()
        context.exit(_dismiss.dismiss(Path.cwd(), stores.sessions, yes, caller=caller))
    except (RepositoryError, ValueError, OSError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)


@click.command("repair", hidden=True, help="Repair the strategy activity record after an interrupted write or a lost tag record")
@_repo_option
@click.pass_context
def repair(context: click.Context, repo: Path | None) -> None:
    from legion.services.guardians._guardian_caller import GuardianCaller
    from legion.services.stores import Stores
    from legion.services.strategy._activity import repair as repair_activity
    from legion.services.strategy._read import StrategyError

    try:
        stores = Stores(_home.resolve_directory(context.meta["session_home"]))
        click.echo(repair_activity(repo or Path.cwd(), stores, GuardianCaller(stores.sessions, os.environ).find))
    except (StrategyError, ValueError) as error:
        click.echo(str(error), err=True)
        context.exit(1)


@click.group(hidden=True, help="Set up this repository for legion orchestration")
def repository() -> None:
    pass


@repository.command("setup", help="Create and commit Private or Shared orchestration files")
@_repo_option
@click.option("--mode", type=click.Choice(["private", "shared"], case_sensitive=False), default="private")
@click.option("--gate")
@click.option("--rules-file")
@click.pass_context
def repository_setup(context: click.Context, repo: Optional[Path], mode: Literal["private", "shared"], gate: Optional[str], rules_file: Optional[str]) -> None:
    from legion.services.repository import _repository

    report_lines(context, lambda: _repository.setup(repo or Path.cwd(), mode, gate, rules_file), (_repository.RepositoryError,))
