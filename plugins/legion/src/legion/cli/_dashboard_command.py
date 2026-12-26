import webbrowser
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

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
@click.option("--browser", is_flag=True, help="Open the live dashboard in your browser.")
@report_options("Print the dashboard as JSON.")
def dashboard(context: click.Context, by: "DashboardGroup", project: Path | None, as_html: bool, as_json: bool, no_color: bool, width: int | None, browser: bool) -> None:
    from legion.reports._dashboard import DashboardReport

    if browser and (as_html or as_json):
        raise click.UsageError("--browser cannot be combined with --json or --html")
    select_home(context, as_json=as_json)
    stores = command_stores(context)
    if browser:
        from legion.host._host_client import HostClient
        from legion.host._result import Result
        from legion.host._service_folder import ServiceFolder
        from legion.reports._report import ReportError
        from legion.services.post.letters import InboxListing

        opening: dict[str, str] = {"by": "project" if context.get_parameter_source("by") == click.core.ParameterSource.DEFAULT else by}
        if project is not None:
            report = DashboardReport(stores, lambda: InboxListing(letters=[]), project=project)
            try:
                selected = report.read().data.project
            except ReportError as error:
                raise click.ClickException(str(error)) from None
            assert selected is not None
            opening["project"] = selected.id
        url = HostClient(ServiceFolder(stores.home)).dashboard_url()
        if isinstance(url, Result):
            click.echo(url.message, err=True)
            context.exit(url.code)
        try:
            opened = webbrowser.open(f"{url}&{urlencode(opening)}")
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            raise click.ClickException("Could not open the default browser.")
        return
    letters = partial(dashboard_letters, stores.home)
    show_report(context, DashboardReport(stores, letters, by=by, project=project), as_json, no_color, width, as_html=as_html)
