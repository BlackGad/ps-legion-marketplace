# `legion swagger` and `legion redoc`: open the API pages of the running service.
from typing import Literal

import click

from legion.cli._command_context import select_home
from legion.cli._dashboard_command import BROWSER_FAILED, open_browser


def open_page(context: click.Context, name: Literal["swagger", "redoc"], title: str) -> None:
    from legion.core._settings_io import SettingsError, load_or_empty
    from legion.host._host_client import HostClient
    from legion.host._result import Result
    from legion.host._service_folder import ServiceFolder

    select_home(context)
    home = context.meta["session_home"]
    try:
        on = getattr(load_or_empty(home, references=False), name)
    except SettingsError as error:
        raise click.ClickException(str(error)) from None
    if not on:
        raise click.ClickException(f"{title} is off. Turn it on in Legion under Options → Service → {title}.")
    url = HostClient(ServiceFolder(home)).page_url(f"/{name}")
    if isinstance(url, Result):
        click.echo(url.message, err=True)
        context.exit(url.code)
    if not open_browser(url):
        raise click.ClickException(f"{BROWSER_FAILED} The page is at {url}")
    click.echo(f"Opened {title} at {url}")


@click.command("swagger", help="Try the API in your browser, on this computer only.")
@click.pass_context
def swagger(context: click.Context) -> None:
    open_page(context, "swagger", "Swagger")


@click.command("redoc", help="Read the API as one page, on this computer only.")
@click.pass_context
def redoc(context: click.Context) -> None:
    open_page(context, "redoc", "ReDoc")
