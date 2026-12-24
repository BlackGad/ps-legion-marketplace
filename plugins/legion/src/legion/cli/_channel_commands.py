from collections.abc import Callable
from pathlib import Path

import click

from legion.cli._command_context import (
    command_stores,
    report_lines,
    select_home,
)
from legion.cli._report_command import report_options, show_report


@click.group(help="List, add, remove or check the owner's channel bindings")
def channel() -> None:
    pass


@channel.command("list", help="List the channel bindings: ID, kind, Guardian and supported tools")
@report_options("Print the channel rows as JSON.")
def channel_list(context: click.Context, as_json: bool, no_color: bool, width: int | None) -> None:
    from legion.cli._roster_view import channel_list_piece
    from legion.cli.reports._report import Reading, report_errors
    from legion.cli.reports._roster import RosterReport
    from legion.core._validate import problem_line
    from legion.services.channels._status import ChannelStatus, channel_status, channel_token_warnings
    from legion.services.status._settings import settings_status

    select_home(context, as_json=as_json)
    stores = command_stores(context)

    def read() -> Reading[list[ChannelStatus]]:
        with report_errors(OSError, ValueError):
            configuration = settings_status(stores.home)
            listing = stores.guardians.list_guardians()
            problems = [*configuration.problems, *listing.problems.values()]
            rows = channel_status(
                configuration.parsed_settings,
                list(listing.guardians),
                problems,
                configuration.channels,
                show_rows=configuration.settings is not None,
                guardians=stores.guardians,
            )
            warnings = channel_token_warnings(stores.home, configuration.settings, configuration.tools, configuration.channels or [])
        return Reading(rows, warnings=[*(problem_line(problem) for problem in problems), *warnings])

    show_report(context, RosterReport("Channels", read, channel_list_piece), as_json, no_color, width)


@channel.command("listen", hidden=True)
@click.option("--channel", required=True)
@click.option("--repo", required=True, type=click.Path(path_type=Path))
@click.option("--launch", "launch_id", required=True)
@click.pass_context
def channel_listen(context: click.Context, channel: str, repo: Path, launch_id: str) -> None:
    from legion.services.channels import _listener

    select_home(context)
    context.exit(_listener.run(channel, repo, launch_id, home=context.meta["session_home"]))


def _report_channel(context: click.Context, change: Callable[[], list[str]], *, as_json: bool = False) -> None:
    from legion.core._settings_io import SettingsError
    from legion.services.accounts._accounts import AccountError
    from legion.services.channels._channel import ChannelError

    select_home(context, as_json=as_json)
    report_lines(context, change, (AccountError, ChannelError, SettingsError, OSError, ValueError), as_json=as_json)


_channel_kind_option = click.option("--kind", required=True, help="the channel kind, such as telegram")


_channel_accounts_option = click.option("--account", "accounts", required=True, multiple=True, help="an account id; repeat for each account")


@channel.command("add", help="Bind a channel to a Guardian")
@click.option("--id", "channel_id", required=True)
@_channel_kind_option
@click.option("--target", required=True, help="the destination, such as a Telegram chat id")
@click.option("--guardian", required=True)
@click.pass_context
def channel_add(context: click.Context, channel_id: str, kind: str, target: str, guardian: str) -> None:
    from legion.services.channels import _channel

    def add() -> list[str]:
        guardians = command_stores(context).guardians
        return [_channel.add(guardians, channel_id, kind, target, guardian)]

    _report_channel(context, add)


@channel.command("remove", help="Remove a channel binding")
@click.option("--id", "channel_id", required=True)
@click.pass_context
def channel_remove(context: click.Context, channel_id: str) -> None:
    from legion.services.channels import _channel

    def remove() -> list[str]:
        sessions = command_stores(context).sessions
        return [_channel.remove(sessions, channel_id)]

    _report_channel(context, remove)


@channel.command("check", help="Show what a channel needs for each account, without starting any CLI")
@_channel_kind_option
@_channel_accounts_option
@click.option("--json", "as_json", is_flag=True, help="Print the report lines as JSON.")
@click.pass_context
def channel_check(context: click.Context, kind: str, accounts: tuple[str, ...], as_json: bool) -> None:
    from legion.services.channels import _channel

    _report_channel(context, lambda: _channel.check(context.meta["session_home"], kind, list(accounts)), as_json=as_json)
