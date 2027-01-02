import webbrowser
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

import click

from legion.cli._command_context import command_stores, select_home

if TYPE_CHECKING:
    from legion.host._result import Result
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


def open_dashboard(home: Path, *, by: "DashboardGroup" = "project", project: str | None = None) -> "Result":
    from legion.host._host_client import HostClient
    from legion.host._result import Result
    from legion.host._service_folder import ServiceFolder

    url = HostClient(ServiceFolder(home)).dashboard_url()
    if isinstance(url, Result):
        return url
    opening = {"by": by}
    if project is not None:
        opening["project"] = project
    if not open_browser(f"{url}&{urlencode(opening)}"):
        return Result(code=1, message=BROWSER_FAILED)
    return Result(code=0, message="")


@click.command("dashboard", help="Open the live dashboard in your default browser.")
@click.option("--by", type=click.Choice(["guardian", "project"]), default="project", help="Group the work by project or by Guardian.")
@click.option("--project", type=click.Path(path_type=Path), help="Show one project, given by its folder.")
@click.option("--json", "as_json", is_flag=True, help="Print the dashboard as JSON.")
@click.pass_context
def dashboard(context: click.Context, by: "DashboardGroup", project: Path | None, as_json: bool) -> None:
    from legion.cli._answer import exit_with_error, print_answer
    from legion.reports._dashboard import DashboardReport
    from legion.reports._report import ReportError
    from legion.services.post.letters import InboxListing

    select_home(context, as_json=as_json)
    stores = command_stores(context)
    if as_json:
        letters = partial(dashboard_letters, stores.home)
        text = partial(dashboard_letter_text, stores.home)
        try:
            reading = DashboardReport(stores, letters, project=project, text=text).read()
        except ReportError as error:
            exit_with_error(context, str(error))
        print_answer(reading.data.model_dump(mode="json", by_alias=True), warnings=reading.warnings)
        return

    project_id = None
    if project is not None:
        report = DashboardReport(stores, lambda: InboxListing(letters=[]), project=project)
        try:
            selected = report.read().data.project
        except ReportError as error:
            raise click.ClickException(str(error)) from None
        assert selected is not None
        project_id = selected.id
    result = open_dashboard(stores.home, by=by, project=project_id)
    if result.message == BROWSER_FAILED:
        raise click.ClickException(result.message)
    if result.code:
        click.echo(result.message, err=True)
        context.exit(result.code)
