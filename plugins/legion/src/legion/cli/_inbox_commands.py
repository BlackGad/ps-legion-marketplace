import click

from legion.cli._command_context import select_home
from legion.cli._report_command import report_options, show_report


@click.group(help="Read letters that need the owner.")
def inbox() -> None:
    pass


@inbox.command("list", help="List letters that need the owner and their reasons.")
@report_options("Print the Inbox as JSON.")
def list_letters(context: click.Context, as_json: bool, no_color: bool, width: int | None) -> None:
    from legion.cli.reports._inbox import InboxReport
    from legion.host._post_client import PostClient, post_http
    from legion.services.guardians._guardian_store import GuardianStore

    select_home(context, as_json=as_json)
    home = context.meta["session_home"]
    with post_http(10) as http:
        show_report(context, InboxReport(PostClient(http, home), GuardianStore(home)), as_json, no_color, width)
