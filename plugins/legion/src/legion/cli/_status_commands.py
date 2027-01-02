from pathlib import Path

import click

from legion.cli._command_context import command_stores, owner_hint, select_home
from legion.cli._report_command import report_options, show_report


@click.command("status", help="Check the health of Legion, its accounts, channels and workers")
@click.option("--test", is_flag=True, help="Also use Post, the start hook and Legion's tools to show that they work.")
@report_options("Print the typed status report as JSON.")
def status(context: click.Context, as_json: bool, no_color: bool, width: int | None, test: bool) -> None:
    from legion.reports._status import StatusReport

    select_home(context, as_json=as_json)
    stores = command_stores(context)

    progress = None if as_json else _status_progress
    show_report(context, StatusReport(stores, owner_hint(context), progress=progress, test=test), as_json, no_color, width)


def _status_progress(message: str) -> None:
    click.echo(message, err=True)


def _limit_check_progress(account: str) -> None:
    click.echo(f"Checking limits for {account}...", err=True)


@click.command(
    "limits",
    short_help="Check account quota",
    help=(
        "Read account quota live without a model turn, with one check per account. Each call shows that call's reading, or unknown with the reason, and live member counts. "
        "A bare text call selects all accounts. JSON reads with configured accounts and all MCP calls require account IDs."
    ),
)
@click.option("--id", "accounts", multiple=True, help="Account to check. Repeat to select several.")
@click.option("--details", is_flag=True, help="Show all windows and resets in the detailed text list.")
@report_options("Print typed limits as JSON. Use --id to name accounts.")
def limits(context: click.Context, accounts: tuple[str, ...], details: bool, as_json: bool, no_color: bool, width: int | None) -> None:
    from legion.reports._limits import LimitsReport

    select_home(context, as_json=as_json)
    report = LimitsReport(context.meta["session_home"], accounts, all_accounts=not as_json, progress=_limit_check_progress, command=owner_hint(context), details=details)
    show_report(context, report, as_json, no_color, width)


def run_page_command(home: Path, args: list[str], page: str) -> None:
    from legion.cli import main

    try:
        code = main.main(["--home", str(home), *args], standalone_mode=False)
        if code:
            click.echo(f"Command exited with status {code}.", err=True)
    except click.ClickException as error:
        error.show()
    except (click.Abort, KeyboardInterrupt):
        click.echo("Cancelled.", err=True)
    click.pause(f"Press any key to return to {page}.")


def service_register_question(version: str | None = None) -> str:
    name = f"Legion {version}" if version else "this copy of Legion"
    return f"Register {name} to start now and at login?"
