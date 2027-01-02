import re
import sys
from collections.abc import Callable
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
@click.option("--switch", "switch_account", is_flag=True, help="Ask before signing out of a local account, then sign in again.")
@click.pass_context
def account_signin(context: click.Context, account_id: str, switch_account: bool) -> None:
    from legion.core import _settings_io
    from legion.core._settings_models import resolve_worker
    from legion.core._skill_limits import tool_label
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
        tool = get_tool(agent.tool)
        legion = owner_hint(context)
        signin = f"{legion} account signin {account_id}"
        signout_args = tool.signout_args if switch_account else None
        if switch_account:
            if agent.provider is not None:
                click.echo(f"Legion cannot sign out of {agent.id}. Open Azure CLI and change the account there:\n  az login")
                context.exit(1)
            if worker.kind != "local" or not signout_args:
                click.echo(f"Legion cannot sign out of {tool_label(tool.id)}. Open it and change the account there:\n  {signin}")
                context.exit(1)
            if not _confirm_switch(home, agent, tool, signin):
                context.exit(0)
        if worker.kind == "local" and not switch_account:
            _show_signin_steps(tool, switching=False)
        try:
            if worker.kind == "container":
                context.exit(_container.container_signin(home, account_id))
            if worker.kind == "ssh":
                context.exit(_setup.signin(home, account_id))
            if signout_args:
                _sign_out(context, home, agent, signout_args, signin)
                _show_signin_steps(tool, switching=True)
            result = run_account_result(agent, tool.signin_args if tool.config_argument is not None else [], home)
        finally:
            _pool.forget(home, agent, worker)
            forget_reading(home, agent, worker)
        if result.stop_reason:
            if switch_account:
                click.echo(f"Sign-in was interrupted after sign-out. To sign in again:\n  {signin}", err=True)
                context.exit(result.code or 1)
            context.exit(0)
        shared_label = tool_label(tool.id) if switch_account and tool.shared_signin else None
        explained = agent.provider is None and _show_signin_result(home, agent, worker, legion, shared_label=shared_label)
        if result.code and not explained:
            click.echo(f"Retry: {signin}", err=True)
        context.exit(result.code)
    except (AccountError, LauncherError, WorkerError, _settings_io.SettingsError, ValueError, OSError) as error:
        click.echo(error_line(str(error), multiline=isinstance(error, _settings_io.SettingsChoicesError)), err=True)
        context.exit(1)


def _confirm_switch(home: Path, agent: "Agent", tool: "ToolDescriptor", signin: str) -> bool:
    from datetime import UTC, datetime

    from legion.core._skill_limits import tool_label
    from legion.services.dispatch._journal import DispatchError, read_dispatches
    from legion.services.sessions._open_conversations import open_conversations
    from legion.services.stores import Stores

    retry = f"  {signin} --switch"
    if sys.stdin is None or not sys.stdin.isatty():
        click.echo(f"Open a terminal to answer the sign-out question, then run:\n{retry}")
        return False
    label = tool_label(tool.id)
    click.echo(f"This signs out every {label} program on this computer." if tool.shared_signin else f"This signs out {agent.id}.")

    def uses_signin(account: str, tool_id: str) -> bool:
        return account == agent.id or (tool.shared_signin and tool_id == tool.id)

    try:
        tasks = [run.id for run in read_dispatches(home, local_only=True) if uses_signin(run.account, run.tool)]
    except (DispatchError, OSError, ValueError):
        tasks = []
        click.echo("Legion could not check which tasks are running. If you sign out, a running task can stop before it is finished.")
    if tasks:
        task = "a task" if len(tasks) == 1 else "tasks"
        affected = "this task" if len(tasks) == 1 else "these tasks"
        click.echo(f"{agent.id} is working on {task} now: {', '.join(tasks)}.\nIf you sign out, {affected} can stop before it is finished.")
    damaged: list[str] = []
    guardians: set[str] = set()
    try:
        stores = Stores(home)
        for item in open_conversations(stores.sessions, datetime.now(UTC), lambda message, _guardian: damaged.append(message)):
            if uses_signin(item.launch.account, item.launch.tool):
                name = stores.guardians.guardian_name(item.session.guardian)
                guardians.add(f"{name} is open on {item.launch.account}.")
    except (OSError, ValueError) as error:
        damaged.append(str(error))
    for line in sorted(guardians):
        click.echo(line)
    if damaged:
        click.echo("Legion could not check every open Guardian.")
    click.echo("Then you sign in again, with this or another account.\n")
    try:
        if click.confirm("Sign out now?"):
            return True
    except click.Abort:
        click.echo()
    click.echo(f"Nothing changed. You are still signed in.\nWhat you can do:\n  Change it later\n  {retry}")
    return False


def _sign_out(context: click.Context, home: Path, agent: "Agent", arguments: list[str], signin: str) -> None:
    from legion.services.accounts._launch import run_account_result
    from legion.services.accounts._launchers import LauncherError

    click.echo("Signing out...")
    try:
        signed_out = run_account_result(agent, arguments, home)
    except (LauncherError, OSError, ValueError) as error:
        raise LauncherError(f"Could not sign out of {agent.id}. {error}\nTry again: {signin} --switch") from error
    if signed_out.code or signed_out.stop_reason:
        click.echo(f"Could not finish signing out of {agent.id}.\nTry again: {signin} --switch", err=True)
        context.exit(signed_out.code or 1)
    click.echo("You are signed out.\n")


def _show_signin_steps(tool: "ToolDescriptor", *, switching: bool) -> None:
    from legion.core._skill_limits import tool_label

    shared = tool.shared_signin and not switching
    if not (shared or tool.signin_hint):
        return
    label = tool_label(tool.id)
    if shared:
        click.echo(f"All {label} programs on this computer use one sign-in.\nIf you sign in or out here, your own {label} changes too.")
    if tool.signin_hint:
        if shared:
            click.echo()
        click.echo(f"In the {label} window:")
        for number, step in enumerate(tool.signin_hint, 1):
            click.echo(f"  {number}. {step}")
        click.echo()
        if sys.stdin is not None and sys.stdin.isatty():
            click.echo(f"Press Enter to open {tool.title}.")
            sys.stdin.readline()


def _show_signin_result(home: Path, agent: "Agent", worker: "ResolvedWorker", legion: str, *, shared_label: str | None) -> bool:
    from legion.services.limits import check_account

    reading = check_account(home, agent, worker=worker, before_probe=lambda: click.echo("Checking the sign-in..."))
    if reading.state == "unlimited":
        return False
    if reading.observed_at is not None:
        click.echo(f"{agent.id} is signed in. Legion can use it now.")
        return True
    reason = reading.reason or "no limit readout"
    if reason == "not signed in":
        click.echo(f"{agent.id} is not signed in yet, so Legion cannot use it.")
        if shared_label:
            click.echo(f"Your own {shared_label} is signed out too.")
        click.echo(f"What you can do:\n  Try again\n    {legion} account signin {agent.id}\n  Do it later\n    Your other accounts work as before.")
        return True
    if reason == "check offline":
        reason = "no internet connection"
    click.echo(f"Legion could not check the sign-in: {reason}.\nIf you finished the steps, you can leave it like this.")
    click.echo(f"What you can do:\n  Check again later\n    {legion} limits --id {agent.id}")
    return False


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
        settings = _settings_io.load_or_empty(context.meta["session_home"])
        guidance = account_guidance(tools, legion=legion, settings=settings)
    except (OSError, ValueError, ToolInstallError, _settings_io.SettingsError) as error:
        click.echo(error_line(str(error), multiline=isinstance(error, _settings_io.SettingsChoicesError)), err=True)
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
    from legion.services.accounts import _accounts
    from legion.services.lifecycle._errors import ERRORS
    from legion.services.lifecycle._home_files import add_notes_step

    home = context.meta["session_home"]

    def foundry() -> list[str]:
        name = account_id or _accounts.next_id(home, _settings_io.load_or_empty(home), tool)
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
