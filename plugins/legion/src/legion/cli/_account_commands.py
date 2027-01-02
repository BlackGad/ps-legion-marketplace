import re
import sys
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Optional

import click

from legion.cli._command_context import (
    owner_hint,
    report_lines,
    select_home,
)
from legion.cli._container_commands import check_container_name
from legion.cli._report_command import report_options, show_report
from legion.core._output import error_line

if TYPE_CHECKING:
    from legion.core._settings_models import Agent, ResolvedWorker, ToolDescriptor


@click.group(help="List, add, sign in to, rename or remove accounts")
@click.pass_context
def account(context: click.Context) -> None:
    if context.invoked_subcommand != "list":  # `list` resolves the home itself, so --json can answer in JSON.
        select_home(context)


def _report_account(context: click.Context, change: Callable[[], list[str]]) -> None:
    from legion.core._settings_io import SettingsError
    from legion.services.accounts._accounts import AccountError
    from legion.services.accounts._launchers import LauncherError
    from legion.services.repository._footprints import FootprintError

    report_lines(context, change, (AccountError, FootprintError, LauncherError, SettingsError, ValueError, OSError))


_account_id_option = click.option("--id", "account_id", required=True, help="the account id")


@account.command("list", help="List the accounts: ID, tool, placement and plugin version")
@report_options("Print the account rows as JSON.")
def account_list(context: click.Context, as_json: bool, no_color: bool, width: int | None) -> None:
    from legion.reports._accounts import AccountsReport

    select_home(context, as_json=as_json)
    show_report(context, AccountsReport(context.meta["session_home"], owner_hint(context)), as_json, no_color, width)


@account.command("models", help="Show or change a Foundry account's deployments")
@_account_id_option
@click.option("--deployment", "deployments", multiple=True)
@click.option("--default", "default_model")
@click.option("--alias", "aliases", multiple=True)
@click.option("--standard", is_flag=True)
@click.option("--list", "list_only", is_flag=True)
@click.pass_context
def account_models(context: click.Context, account_id: str, deployments: tuple[str, ...], default_model: Optional[str], aliases: tuple[str, ...], standard: bool, list_only: bool) -> None:
    from legion.services.accounts import _accounts

    if standard and (aliases or default_model):
        raise click.UsageError("--standard cannot be combined with --alias or --default")
    selected_aliases = [] if aliases == ("",) else list(aliases) if aliases else None
    _report_account(context, lambda: _accounts.models(context.meta["session_home"], account_id, list(deployments), default_model, selected_aliases, standard, list_only))


@account.command("signin", help="Open interactive sign-in for an account")
@click.argument("account_id", metavar="ID")
@click.pass_context
def account_signin(context: click.Context, account_id: str) -> None:
    from legion.core import _settings_io
    from legion.core._settings_models import resolve_worker
    from legion.services.accounts._accounts import AccountError, get_tool
    from legion.services.accounts._launch import run_account_result
    from legion.services.accounts._launchers import LauncherError
    from legion.services.limits import _pool
    from legion.services.limits._summary import forget_reading
    from legion.services.workers import WorkerError, _container, _setup

    home = context.meta["session_home"]
    try:
        settings = _settings_io.load(home)
        agent = next((row for row in settings.agents if row.id == account_id), None)
        if agent is None:
            raise AccountError(f"unknown account '{account_id}'")
        worker = resolve_worker(settings, agent.worker)
        try:
            if worker.kind == "container":
                context.exit(_container.container_signin(home, account_id))
            if worker.kind == "ssh":
                context.exit(_setup.signin(home, account_id))
            tool = get_tool(agent.tool)
            _show_signin_steps(tool)
            result = run_account_result(agent, tool.signin_args if not tool.config_env else [], home)
        finally:
            _pool.forget(home, agent, worker)
            forget_reading(home, agent, worker)
        if result.stop_reason:
            context.exit(0)
        legion = owner_hint(context)
        if result.code:
            click.echo(f"Retry: {legion} account signin {account_id}", err=True)
        _show_signin_result(home, agent, worker, legion)
        context.exit(result.code)
    except (AccountError, LauncherError, WorkerError, _settings_io.SettingsError, ValueError, OSError) as error:
        click.echo(error_line(str(error)), err=True)
        context.exit(1)


def _show_signin_steps(tool: "ToolDescriptor") -> None:
    from legion.core._skill_limits import tool_label

    if not (tool.shared_signin or tool.signin_hint):
        return
    label = tool_label(tool.id)
    if tool.shared_signin:
        click.echo(f"All {label} programs on this computer use one sign-in.\nIf you sign in or out here, your own {label} changes too.")
    if tool.signin_hint:
        if tool.shared_signin:
            click.echo()
        click.echo(f"In the {label} window:")
        for number, step in enumerate(tool.signin_hint, 1):
            click.echo(f"  {number}. {step}")
        click.echo()
        if sys.stdin is not None and sys.stdin.isatty():
            click.echo(f"Press Enter to open {tool.title}.")
            sys.stdin.readline()


def _show_signin_result(home: Path, agent: "Agent", worker: "ResolvedWorker", legion: str) -> None:
    from legion.core._skill_limits import load_limits
    from legion.services.limits import check_account

    click.echo("Checking the sign-in...")
    reason = "no limit readout"
    try:
        if hasattr(load_limits(agent.tool), "read_pipe"):
            reading = check_account(home, agent, worker=worker)
            # An unlimited snapshot can come from local provider settings alone.
            if reading.observed_at is not None and reading.state != "unlimited":
                click.echo(f"{agent.id} is signed in. Legion can use it now.")
                return
            reason = reading.reason or reason
    except (OSError, RuntimeError, ValueError):
        reason = "could not read limit status"
    if reason == "not signed in":
        click.echo(f"{agent.id} is not signed in yet, so Legion cannot use it.")
        click.echo(f"What you can do:\n  Try again\n    {legion} account signin {agent.id}\n  Do it later\n    Your other accounts work as before.")
        return
    if reason == "check offline":
        reason = "no internet connection"
    click.echo(f"Legion could not check the sign-in: {reason}.\nIf you finished the steps, you can leave it like this.")
    click.echo(f"What you can do:\n  Check again later\n    {legion} limits --id {agent.id}")


def _account_add_tool(context: click.Context, tool: str | None, account_id: str | None) -> str:
    from legion.core import _settings_io
    from legion.core._settings_models import NAME_PATTERN
    from legion.core._validate import load_tool_descriptor
    from legion.services.installation._tool_install import ToolInstallError, load_tools
    from legion.services.lifecycle._account_guidance import account_guidance

    legion = owner_hint(context)
    try:
        if tool is not None and load_tool_descriptor(tool) is not None:
            return tool
        tools = load_tools()
        settings = None
        with suppress(_settings_io.SettingsError):
            settings = _settings_io.load_or_empty(context.meta["session_home"])
        guidance = account_guidance(tools, legion=legion, settings=settings)
    except (OSError, ValueError, ToolInstallError) as error:
        click.echo(error_line(str(error)), err=True)
        context.exit(1)
    if tool is None:
        click.echo("\n".join(guidance), err=True)
        context.exit(2)
    click.echo(error_line(f"{tool!r} is not a tool."), err=True)
    click.echo("\n".join(guidance), err=True)
    prefix = max((item.id for item in tools if tool.startswith(item.id)), key=len, default=None)
    if prefix:
        name = account_id or tool
        if not re.fullmatch(NAME_PATTERN, name):
            name = f"{prefix}-personal"
        click.echo(f"Try: {legion} account add {prefix} {name}", err=True)
    return context.exit(1)


@account.command("add", help="Add an account. Omit TOOL to see the tools, or omit placement options for a local account.")
@click.argument("tool", required=False)
@click.option("--yes", is_flag=True, help="Apply without asking.")
@click.argument("account_id", required=False, metavar="[ID]")
@click.option("--remote", metavar="ALIAS", help="Use this SSH alias.")
@click.option("--container", "container_name", metavar="NAME", help="Use a named container environment. Pass default to use Legion's own container.")
@click.option("--source", hidden=True, help="where the plugin installer takes legion from")
@click.option("--approval", hidden=True, help="Apply a specific preview.")
@click.option("--provider", type=click.Choice(["foundry"]))
@click.option("--endpoint")
@click.option("--deployment", "deployments", multiple=True)
@click.option("--default", "default_model")
@click.option("--alias", "aliases", multiple=True)
@click.option("--standard", is_flag=True)
@click.option("--list", "list_only", is_flag=True)
@click.pass_context
def account_add(
    context: click.Context,
    tool: str | None,
    yes: bool,
    account_id: str | None,
    remote: str | None,
    container_name: str | None,
    source: str | None,
    approval: str | None,
    provider: str | None,
    endpoint: str | None,
    deployments: tuple[str, ...],
    default_model: str | None,
    aliases: tuple[str, ...],
    standard: bool,
    list_only: bool,
) -> None:
    from legion.core._settings_models import NAME_PATTERN

    tool = _account_add_tool(context, tool, account_id)
    if remote is not None and container_name is not None:
        click.echo(error_line("Choose either --remote or --container."), err=True)
        context.exit(1)
    worker_id = "local"
    if remote is not None:
        if not re.fullmatch(NAME_PATTERN, remote):
            click.echo(error_line("Use a lowercase SSH alias starting with a letter."), err=True)
            context.exit(1)
        worker_id = f"ssh:{remote}"
    elif container_name is not None:
        check_container_name(context, container_name)
        worker_id = "container" if container_name == "default" else f"container:{container_name}"
    if standard and (aliases or default_model):
        raise click.UsageError("--standard cannot be combined with --alias or --default")
    if worker_id != "local" and (provider is not None or endpoint or deployments or default_model or aliases or standard or list_only or source is not None):
        raise click.UsageError("Foundry and installer options require a local account")
    if provider is None:
        if endpoint or deployments or default_model or aliases or standard or list_only:
            raise click.UsageError("Foundry options require --provider foundry")
        from legion.services.lifecycle._account_add import add_account

        context.exit(add_account(context.meta["session_home"], tool, account_id, worker_id, yes=yes, source=source, legion=owner_hint(context), approval=approval))
    if not endpoint:
        raise click.UsageError("--endpoint is required for Foundry")
    if approval is not None:
        raise click.UsageError("--approval belongs to the add preview that printed it")
    from legion.core import _settings_io
    from legion.core._apply import (
        Plan,
        Step,
        StepResult,
        apply,
    )
    from legion.core._settings_models import resolve_worker
    from legion.core._validate import shared_signin_account
    from legion.services.accounts import _accounts
    from legion.services.lifecycle._account_guidance import shared_signin_guidance
    from legion.services.lifecycle._errors import ERRORS
    from legion.services.lifecycle._home_files import add_notes_step

    home = context.meta["session_home"]

    def foundry() -> list[str]:
        settings = _settings_io.load_or_empty(home)
        descriptor = _accounts.get_tool(tool)
        if not list_only and (occupied := shared_signin_account(settings, descriptor, resolve_worker(settings, None))):
            click.echo("\n".join(shared_signin_guidance(descriptor, occupied.id, owner_hint(context)).lines()))
            return context.exit(1)
        name = account_id or _accounts.next_id(home, settings, tool)
        change = _accounts.prepare_foundry(home, name, tool, endpoint, list(deployments), default_model, list(aliases), standard, list_only)
        if isinstance(change, list):
            return change

        def save(_say: Callable[[str], None]) -> StepResult:
            return StepResult("created", change()[0])

        step = Step(f"Add {name} ({tool}, Foundry)", name, _accounts.new_folder(home, name), save, stop_on_failure=True)
        changes = Plan("add", [step])
        add_notes_step(changes, home)
        return context.exit(apply(changes, yes=yes, errors=ERRORS).exit_code)

    _report_account(context, foundry)


@account.command("rename", help="Give an account a new id; its folder stays")
@click.argument("account_id", metavar="ID")
@click.argument("new_id")
@click.pass_context
def account_rename(context: click.Context, account_id: str, new_id: str) -> None:
    from legion.services.accounts import _accounts

    _report_account(context, lambda: _accounts.rename(context.meta["session_home"], account_id, new_id))


@account.command("remove", help="Remove an account (its folder is kept)")
@click.argument("account_id", metavar="ID")
@click.option("--forget", is_flag=True, help="Forget the account here even if its worker cannot be reached (it stays set up on the worker).")
@click.pass_context
def account_remove(context: click.Context, account_id: str, forget: bool) -> None:
    from legion.services.accounts import _remove

    _report_account(context, lambda: _remove.remove(context.meta["session_home"], account_id, forget=forget))
