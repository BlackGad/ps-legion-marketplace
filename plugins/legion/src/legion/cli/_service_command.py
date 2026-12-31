import click

from legion.cli._command_context import select_home
from legion.core._service_contract import SERVICE_COMMANDS


@click.command(help="Check or manage the Legion service for this home.")
@click.argument("command", type=click.Choice(SERVICE_COMMANDS))
@click.pass_context
def service(context: click.Context, command: str) -> None:
    try:
        from legion.host._container import execute
    except ModuleNotFoundError:
        raise click.ClickException("The Legion service is unavailable in this installation.") from None

    select_home(context)
    result = execute(command, context.meta["session_home"])
    click.echo(result.message)
    context.exit(result.code)
