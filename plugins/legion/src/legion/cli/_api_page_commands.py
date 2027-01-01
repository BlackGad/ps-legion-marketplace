# `legion swagger` and `legion redoc`: open the API pages of the running service.
from importlib import import_module
from pathlib import Path
from time import monotonic, sleep
from typing import TYPE_CHECKING, Literal

import click

from legion.cli._command_context import select_home
from legion.cli._dashboard_command import BROWSER_FAILED, open_browser

if TYPE_CHECKING:
    from legion.host._host_client import HostClient


def start_service(client: "HostClient") -> None:
    click.echo("Starting the Legion service...")
    host = import_module("legion.host._container")
    with host.build_container(client.folder.home) as container:
        result = container.require(host.HostCommands).register()
    if result.code:
        raise click.ClickException(result.message)
    deadline = monotonic() + 5
    while client.status().code and monotonic() < deadline:
        sleep(0.1)


def open_page(home: Path, name: Literal["swagger", "redoc"], title: str) -> None:
    from legion.core._settings_io import SettingsError, load_or_empty
    from legion.host._host_client import HostClient
    from legion.host._result import Result
    from legion.host._service_folder import ServiceFolder

    try:
        on = getattr(load_or_empty(home, references=False), name)
    except SettingsError as error:
        raise click.ClickException(str(error)) from None
    if not on:
        raise click.ClickException(f"{title} is off. Turn it on in Legion under Options → Service → {title}.")
    client = HostClient(ServiceFolder(home))
    url = client.page_url(f"/{name}")
    if isinstance(url, Result) and url.code == 1:
        start_service(client)
        url = client.page_url(f"/{name}")
    if isinstance(url, Result):
        raise click.ClickException(url.message)
    if not open_browser(url):
        raise click.ClickException(f"{BROWSER_FAILED} The page is at {url}")
    click.echo(f"Opened {title} at {url}")


@click.command("swagger", help="Try the API in your browser, on this computer only.")
@click.pass_context
def swagger(context: click.Context) -> None:
    select_home(context)
    open_page(context.meta["session_home"], "swagger", "Swagger")


@click.command("redoc", help="Read the API as one page, on this computer only.")
@click.pass_context
def redoc(context: click.Context) -> None:
    select_home(context)
    open_page(context.meta["session_home"], "redoc", "ReDoc")
