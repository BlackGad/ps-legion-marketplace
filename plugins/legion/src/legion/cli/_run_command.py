import click

from legion.cli._command_context import owner_hint
from legion.core._output import error_line


# Starts an account's program with its config folder: `legion run --account <id> -- <tool arguments>`.
@click.command("run", help="Run an account's tool with that account's folder", context_settings={"ignore_unknown_options": True, "allow_interspersed_args": False})
@click.option("--account", required=True)
@click.argument("arguments", nargs=-1, type=click.UNPROCESSED)
@click.pass_context
def run_command(context: click.Context, account: str, arguments: tuple[str, ...]) -> None:
    from legion.core._settings_io import SettingsError
    from legion.services.accounts._accounts import AccountError
    from legion.services.accounts._launch import run_account
    from legion.services.accounts._launchers import LauncherError, NewTerminalError

    try:
        context.exit(run_account(account, list(arguments), context.meta["session_home"]))
    except NewTerminalError as error:
        command = None if arguments else f"{owner_hint(context)} run --account {account}"
        click.echo(f"Error: {error.retry(command)}", err=True)
        context.exit(1)
    except (AccountError, LauncherError, SettingsError, ValueError, OSError) as error:
        click.echo(error_line(str(error)), err=True)
        context.exit(1)
