# `legion` with no verb, or with launch flags only.
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import click

from legion.cli._command_context import command_stores, owner_hint

if TYPE_CHECKING:
    from legion.services.launch._request import LaunchRequest


LAUNCH_HELP = "Open the start page or launch a session"


def report_overseer(context: click.Context, request: "LaunchRequest", *, show_start: bool = False) -> None:
    stores = command_stores(context)

    owner_command = owner_hint(context)
    no_color = context.find_root().color is False

    interactive_page = show_start and sys.stdin.isatty() and sys.stdout.isatty()

    from functools import partial

    from legion.cli._session_launch import launch_selected

    launch = partial(
        launch_selected,
        request=request,
        stores=stores,
        owner_command=owner_command,
        no_color=no_color,
        interactive_page=interactive_page,
    )
    if interactive_page:
        from legion.cli._page_builders import start_page
        from legion.console import Cell

        line = context.meta.get("repair_notice")
        notice = Cell(line, role="done") if line else None
        code = start_page(stores, owner_command, no_color=no_color, launch=launch).show(notice=notice)
    else:
        code = launch(None)
    context.exit(code or 0)


def launch_command() -> click.Command:
    @click.command("", help=LAUNCH_HELP)
    @click.option("--session", "session_id", help="Continue this short session ID. Use --account to choose the account.")
    @click.option("--account")
    @click.option("--guardian", help="Choose an existing Guardian for the session.")
    @click.option("--tool")
    @click.option("--repo", type=click.Path(path_type=Path), help="The folder to open (default: current folder).")
    @click.option("--argument", "arguments", multiple=True, help="A literal tool argument; repeat for each word (use --argument=--flag for flags).")
    @click.pass_context
    def launch(
        context: click.Context,
        account: Optional[str],
        guardian: str | None,
        tool: Optional[str],
        repo: Optional[Path],
        arguments: tuple[str, ...],
        session_id: str | None,
    ) -> None:
        if session_id is not None and any(value is not None for value in (guardian, tool, repo)):
            raise click.UsageError("--session cannot be combined with --guardian, --tool or --repo")
        from legion.services.guardians._guardian_choice import GuardianChoice
        from legion.services.launch._request import LaunchRequest

        request = LaunchRequest(
            repo or Path.cwd(),
            guardian=GuardianChoice(guardian, "explicit") if guardian is not None else None,
            account=account,
            tool=tool,
            arguments=list(arguments),
            session_id=session_id,
        )
        report_overseer(context, request)

    return launch
