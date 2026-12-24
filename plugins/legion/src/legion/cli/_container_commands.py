from pathlib import Path

import click

from legion.cli._command_context import report_lines, select_home
from legion.core._output import error_line


@click.group(help="Manage container environments")
def container() -> None:
    pass


def check_container_name(context: click.Context, name: str) -> None:
    from legion.core._settings_models import INVALID_CONTAINER_NAME, valid_container_name

    if not valid_container_name(name):
        click.echo(error_line(INVALID_CONTAINER_NAME), err=True)
        context.exit(1)


@container.command("lock", help="Approve a named container environment")
@click.argument("name")
@click.option("--build-secret", metavar="NAME", multiple=True, help="Grant a host variable to the Dockerfile build.")
@click.option("--runtime-secret", metavar="NAME", multiple=True, help="Record a host variable name approved for runtime.")
@click.pass_context
def container_lock(context: click.Context, name: str, build_secret: tuple[str, ...], runtime_secret: tuple[str, ...]) -> None:
    from legion.services.dispatch import container_environments
    from legion.services.dispatch._security import SecurityError

    select_home(context)
    try:
        result = container_environments.lock_environment(
            context.meta["session_home"],
            Path.cwd(),
            name,
            build_secrets=build_secret,
            runtime_secrets=runtime_secret,
            progress=lambda message: click.echo(message, err=True),
        )
    except (container_environments.ContainerEnvironmentError, SecurityError) as error:
        click.echo(error_line(str(error)), err=True)
        context.exit(1)
    click.echo(result)


@container.command("info", help="Show a container environment. Omit NAME or use default to select Legion's own container.")
@click.argument("name", required=False, default="default")
@click.option("--json", "as_json", is_flag=True, help="Print the report lines as JSON.")
@click.pass_context
def container_info(context: click.Context, name: str, as_json: bool) -> None:
    from legion.core._settings_io import SettingsError
    from legion.services.dispatch.container_environments import ContainerEnvironmentError, environment_info

    select_home(context, as_json=as_json)
    home = context.meta["session_home"]
    report_lines(context, lambda: environment_info(home, Path.cwd(), name), (ContainerEnvironmentError, SettingsError, OSError), as_json=as_json)
