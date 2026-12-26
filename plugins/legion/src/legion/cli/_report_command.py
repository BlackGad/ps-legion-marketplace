import sys
from collections.abc import Callable
from typing import TYPE_CHECKING

import click

from legion.cli._output_options import no_color_option, width_option

if TYPE_CHECKING:
    from legion.reports._report import Report


def report_options(json_help: str, *, history: bool = False) -> Callable[[Callable[..., None]], Callable[..., None]]:
    def options(function: Callable[..., None]) -> Callable[..., None]:
        command = no_color_option(width_option(click.pass_context(function)))
        if history:
            command = click.option("--all", "all_items", is_flag=True, help="Also read closed items from history.")(command)
        return click.option("--json", "as_json", is_flag=True, help=json_help)(command)

    return options


def show_report(context: click.Context, report: "Report", as_json: bool, no_color: bool, width: int | None, *, as_html: bool = False) -> None:
    from legion.cli._report_output import ReportOutput

    output = ReportOutput(sys.stdout, sys.stderr, as_json=as_json, no_color=no_color or context.color is False, width=width, as_html=as_html)
    code = output.show(report)
    if code:
        context.exit(code)
