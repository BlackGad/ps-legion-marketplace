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


BROWSER_FAILED = "Could not open the default browser. Check your default browser settings and try again."


def open_browser(url: str) -> bool:
    try:
        return webbrowser.open(url)
    except (OSError, webbrowser.Error):
        return False


def dashboard_letter_text(home: Path, letter_id: str) -> str:
    from legion.host._post_client import PostClient, post_http
    from legion.services.post.letters import InboxLetter, InboxRequest

    with post_http(2) as http:
        return PostClient(http, home).inbox(InboxRequest(action="open", letter_id=letter_id), InboxLetter).manifest.text


@click.command("dashboard", help="Open the live dashboard in your default browser.")
@click.option("--by", type=click.Choice(["guardian", "project"]), default="project", help="Group the work by project or by Guardian.")
@click.option("--project", type=click.Path(path_type=Path), help="Show one project, given by its folder.")
@click.option("--html", "as_html", is_flag=True, help="Print one HTML page.")
@click.option("--text", "as_text", is_flag=True, help="Print the dashboard once as text.")
@report_options("Print the dashboard as JSON.")
def dashboard(context: click.Context, by: "DashboardGroup", project: Path | None, as_html: bool, as_text: bool, as_json: bool, no_color: bool, width: int | None) -> None:
    from legion.reports._dashboard import DashboardReport

    if sum((as_text, as_html, as_json)) > 1:
        raise click.UsageError("Choose only one of --text, --html, and --json.")
    if (no_color or width is not None) and not (as_text or as_html):
        raise click.UsageError("--no-color and --width require --text or --html.")
    select_home(context, as_json=as_json)
    stores = command_stores(context)
    if not (as_text or as_html or as_json):
        from legion.host._host_client import HostClient
        from legion.host._result import Result
        from legion.host._service_folder import ServiceFolder
        from legion.reports._report import ReportError
        from legion.services.post.letters import InboxListing

        opening = {"by": by}
        if project is not None:
            report = DashboardReport(stores, lambda: InboxListing(letters=[]), project=project)
            try:
                selected = report.read().data.project
            except ReportError as error:
                raise click.ClickException(str(error)) from None
            assert selected is not None
            opening["project"] = selected.id
        fallback = "Run `legion dashboard --text` to read the dashboard without the service or a browser."
        url = HostClient(ServiceFolder(stores.home)).dashboard_url()
        if isinstance(url, Result):
            click.echo(f"{url.message}\n{fallback}", err=True)
            context.exit(url.code)
        if not open_browser(f"{url}&{urlencode(opening)}"):
            raise click.ClickException(f"{BROWSER_FAILED} {fallback}")
        return
    letters = partial(dashboard_letters, stores.home)
    text = partial(dashboard_letter_text, stores.home) if as_json else None
    show_report(context, DashboardReport(stores, letters, by=by, project=project, text=text), as_json, no_color, width, as_html=as_html)
