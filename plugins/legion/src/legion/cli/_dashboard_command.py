from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

import click

from legion.cli._command_context import command_stores, select_home
from legion.cli._report_command import report_options, show_report

if TYPE_CHECKING:
    from legion.reports._dashboard import DashboardGroup
    from legion.services.post.letters import InboxListing


def dashboard_letters(home: Path) -> "InboxListing":
    from legion.host._post_client import PostClient, post_http
    from legion.services.post.letters import InboxListing, InboxRequest

    with post_http(2) as http:
        return PostClient(http, home).inbox(InboxRequest(action="list"), InboxListing)


@click.command("dashboard", help="See what is being worked on, by Guardian or by project")
@click.option("--by", type=click.Choice(["guardian", "project"]), default="guardian", help="Group the work by Guardian or by project.")
@click.option("--project", type=click.Path(path_type=Path), help="Show one project, given by its folder.")
@click.option("--html", "as_html", is_flag=True, help="Print one HTML page.")
@report_options("Print the dashboard as JSON.")
def dashboard(context: click.Context, by: "DashboardGroup", project: Path | None, as_html: bool, as_json: bool, no_color: bool, width: int | None) -> None:
    from legion.reports._dashboard import DashboardReport

    select_home(context, as_json=as_json)
    stores = command_stores(context)
    letters = partial(dashboard_letters, stores.home)
    show_report(context, DashboardReport(stores, letters, by=by, project=project), as_json, no_color, width, as_html=as_html)
