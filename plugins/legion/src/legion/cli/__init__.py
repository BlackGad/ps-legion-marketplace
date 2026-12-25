# Starts the program and puts the command groups together; each group has its own file.
import io
import os
import sys
from contextlib import suppress
from pathlib import Path
from typing import Any, Optional

import click

from legion.cli._command_context import select_home
from legion.cli._launch_command import LAUNCH_HELP, launch_command, report_overseer
from legion.cli._output_options import no_color_option
from legion.cli._wait_letters_command import wait_letters_command
from legion.core import _plugin, _self_replacement


def _show_version(context: click.Context, _parameter: click.Parameter, value: bool) -> None:
    if not value:
        return
    from legion.core._settings_models import PluginManifest

    manifest = PluginManifest.model_validate_json((_plugin.PLUGIN_ROOT / "plugin.json").read_text(encoding="utf-8"))
    click.echo(f"{context.find_root().info_name} {manifest.version}")
    context.exit()


# Internal hooks and the runner handle member mode themselves, as does `mcp`.
_MEMBER_COMMANDS = {"_turn-end", "_wait-letters", "_dispatch-run", "mcp"}

_OWNER_COMMAND_GROUPS = (
    ("Start work", ("run",)),
    ("See how things are", ("status", "limits", "inbox", "guardian", "session", "goals", "backlog")),
    ("Keep Legion installed", ("install", "update", "uninstall", "service")),
    ("Accounts and machines", ("account", "remote", "container")),
    ("Talking to the overseer", ("channel",)),
    ("Tools from a shell", ("mcp",)),
)


# Flags before any verb (`legion --no-channel`) belong to the Python overseer launch.
class _LegionGroup(click.Group):
    def get_command(self, ctx: click.Context, cmd_name: str) -> click.Command | None:
        if cmd_name != "_wait-letters":
            self.load_commands()
        return super().get_command(ctx, cmd_name)

    def list_commands(self, ctx: click.Context) -> list[str]:
        self.load_commands()
        return super().list_commands(ctx)

    def load_commands(self) -> None:
        if "run" in self.commands:
            return
        # The letter hook only needs the launch receipt, local HTTP and the stop signal.
        from legion.cli._account_commands import account
        from legion.cli._backlog_commands import backlog
        from legion.cli._channel_commands import channel
        from legion.cli._container_commands import container
        from legion.cli._dispatch_commands import dispatch_runner, forget_container_command, wait_command
        from legion.cli._goals_commands import goals
        from legion.cli._guardian_commands import guardian
        from legion.cli._inbox_commands import inbox
        from legion.cli._lifecycle_commands import install, uninstall, update
        from legion.cli._mcp_command import mcp_command
        from legion.cli._remote_commands import remote
        from legion.cli._repository_commands import dismiss, repair, repository
        from legion.cli._run_command import run_command
        from legion.cli._service_command import service
        from legion.cli._session_commands import session
        from legion.cli._status_commands import limits, status
        from legion.cli._tool_commands import tool
        from legion.cli._turn_end_command import turn_end_command
        from legion.cli._worker_commands import remote_command, worker_apply_command

        for command in (
            account,
            backlog,
            channel,
            container,
            dispatch_runner,
            forget_container_command,
            wait_command,
            goals,
            guardian,
            install,
            uninstall,
            update,
            mcp_command,
            remote,
            dismiss,
            repair,
            repository,
            service,
            session,
            limits,
            status,
            inbox,
            tool,
            turn_end_command,
            remote_command,
            worker_apply_command,
            run_command,
        ):
            self.add_command(command)

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        was_retired = _self_replacement.tool_environment_retired
        _self_replacement.tool_environment_retired = False
        try:
            return super().__call__(*args, **kwargs)
        except BaseException as error:
            if not _self_replacement.tool_environment_retired:
                raise
            if isinstance(error, SystemExit):
                code = error.code
                if not isinstance(code, int):
                    if code is not None:
                        click.echo(code, err=True)
                    code = int(code is not None)
            else:
                sys.__excepthook__(type(error), error, error.__traceback__)
                code = 1
            # Click has finished reporting and unwound the command's cleanup.
            # Interpreter shutdown could still import files from the retired environment.
            for stream in (sys.stdout, sys.stderr):
                # A flush failure must leave the chosen exit code intact.
                with suppress(BaseException):
                    stream.flush()
            os._exit(code)
        finally:
            _self_replacement.tool_environment_retired = was_retired

    def format_commands(self, ctx: click.Context, formatter: click.HelpFormatter) -> None:
        self.load_commands()
        for heading, names in _OWNER_COMMAND_GROUPS:
            rows = [(name, self.commands[name].get_short_help_str(limit=68)) for name in names]
            if heading == "Start work":
                rows.insert(0, ("legion", LAUNCH_HELP))
            with formatter.section(heading):
                formatter.write_dl(rows)

    def parse_args(self, ctx: click.Context, args: list[str]) -> list[str]:
        ctx.meta["words"] = list(args)
        return super().parse_args(ctx, args)

    def resolve_command(self, ctx: click.Context, args: list[str]) -> tuple[Optional[str], Optional[click.Command], list[str]]:
        if args and args[0].startswith("-"):
            return "", launch_command(), args
        return super().resolve_command(ctx, args)


@click.group(
    cls=_LegionGroup,
    invoke_without_command=True,
    context_settings={"ignore_unknown_options": True},
    help=(
        "Open the start page with legion. The tool opens in the current terminal. "
        "Without an interactive page, use --session <short id> to continue or --guardian <id> --account <id> to start a new session."
    ),
)
@click.option("--version", is_flag=True, is_eager=True, expose_value=False, callback=_show_version, help="Show the version and exit.")
@click.option("--home", type=click.Path(path_type=Path), help="Use this folder as the parent of .legion.")
@no_color_option
@click.pass_context
def main(context: click.Context, home: Optional[Path], no_color: bool) -> None:
    from legion.core._launch_record import is_member

    if no_color:
        context.color = False
    # A pipe on Windows defaults to the ANSI code page; messages carry any text.
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    command = context.invoked_subcommand
    if is_member(os.environ) and command not in _MEMBER_COMMANDS:
        _refuse_member(context)
    context.meta["explicit_home"] = home
    # These commands select the home after Click has parsed the subcommand or its JSON flag.
    if command in {"_wait-letters", "mcp", "status", "limits", "inbox", "guardian", "session", "goals", "backlog", "update", "container", "channel", "account", "service"}:
        return
    select_home(context)
    if command is None:
        from legion.services.launch._request import LaunchRequest

        report_overseer(context, LaunchRequest(Path.cwd()), show_start=True)


def _refuse_member(context: click.Context) -> None:
    message = "Legion members cannot run legion commands"
    if "--json" in context.meta["words"]:
        from legion.cli._answer import exit_with_error

        exit_with_error(context, message)
    raise click.ClickException(message)


main.add_command(wait_letters_command)
