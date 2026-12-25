from pathlib import Path

import click

from legion.cli._command_context import select_home
from legion.cli._report_command import report_options, show_report


@click.group(help="Read parked requests and scope that was cut")
def backlog() -> None:
    pass


@backlog.command("list", help="List backlog items: ordered first, then not ordered")
@report_options("Print the typed result as JSON.", history=True)
def backlog_list(context: click.Context, as_json: bool, all_items: bool, no_color: bool, width: int | None) -> None:
    from legion.reports._strategy import StrategyReport

    select_home(context, as_json=as_json)
    show_report(context, StrategyReport("backlog", Path.cwd(), all_items, home=context.meta["session_home"]), as_json, no_color, width)


@backlog.command("show", help="Show one backlog item by id")
@click.argument("item")
@report_options("Print the typed result as JSON.", history=True)
def backlog_show(context: click.Context, item: str, as_json: bool, all_items: bool, no_color: bool, width: int | None) -> None:
    from legion.reports._strategy import StrategyReport

    select_home(context, as_json=as_json)
    show_report(context, StrategyReport("backlog", Path.cwd(), all_items, item, home=context.meta["session_home"]), as_json, no_color, width)
