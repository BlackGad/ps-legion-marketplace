import click

from legion.cli._command_context import command_stores, owner_hint, select_home
from legion.cli._report_command import report_options, show_report


@click.group(help="See your Guardians")
def guardian() -> None:
    pass


@guardian.command("list", help="List Guardians and their sessions")
@report_options("Print Guardian rows as JSON.")
def guardian_list(context: click.Context, as_json: bool, no_color: bool, width: int | None) -> None:
    from legion.cli.reports._guardians import GuardiansReport

    select_home(context, as_json=as_json)
    stores = command_stores(context)

    report = GuardiansReport(stores, owner_hint(context))
    show_report(context, report, as_json, no_color, width)
