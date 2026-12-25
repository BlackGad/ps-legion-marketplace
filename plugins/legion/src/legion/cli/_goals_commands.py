from pathlib import Path

import click

from legion.cli._command_context import select_home
from legion.cli._report_command import report_options, show_report


@click.group(help="Read the roadmap of goals, milestones and tasks")
def goals() -> None:
    pass


@goals.command("list", help="List all open goals, milestones and tasks in order")
@report_options("Print the typed result as JSON.", history=True)
def goals_list(context: click.Context, as_json: bool, all_items: bool, no_color: bool, width: int | None) -> None:
    from legion.reports._strategy import StrategyReport

    select_home(context, as_json=as_json)
    show_report(context, StrategyReport("goals", Path.cwd(), all_items, home=context.meta["session_home"]), as_json, no_color, width)


@goals.command("show", help="Show one goal by id or by a unique part of its title")
@click.argument("goal")
@report_options("Print the typed result as JSON.", history=True)
def goals_show(context: click.Context, goal: str, as_json: bool, all_items: bool, no_color: bool, width: int | None) -> None:
    from legion.reports._strategy import StrategyReport

    select_home(context, as_json=as_json)
    show_report(context, StrategyReport("goals", Path.cwd(), all_items, goal, home=context.meta["session_home"]), as_json, no_color, width)
