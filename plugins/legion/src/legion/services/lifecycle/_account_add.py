# Add an account on this machine, in a container or on an SSH worker.

import re
from collections.abc import Callable
from functools import partial
from pathlib import Path

import click

from legion.core import _generated, _settings_io
from legion.core._apply import Plan
from legion.core._output import error_line, sign_in_lines
from legion.core._settings_models import (
    NAME_PATTERN,
    PersonalisationSettings,
    ResolvedWorker,
    ToolDescriptor,
    container_name,
    parse_worker,
    resolve_worker,
)
from legion.core._validate import placement_refusal, shared_signin_account
from legion.services.accounts import _accounts
from legion.services.dispatch import DispatchError
from legion.services.lifecycle._account_guidance import shared_signin_guidance
from legion.services.lifecycle._account_profile import AccountProfilePlanner
from legion.services.lifecycle._approval import Approval
from legion.services.lifecycle._errors import INSTALL_ERRORS, LifecycleError
from legion.services.lifecycle._home_files import add_notes_step
from legion.services.lifecycle._saved_path import saved_path
from legion.services.workers import WorkerError, _deploy


def _operand(value: str) -> str:
    return value if re.fullmatch(NAME_PATTERN, value) else _generated.owner_shell_literal(value)


# The command that adds this account again, for retry and approval lines.
def _add_command(legion: str, tool_id: str, flags: str, account_id: str | None) -> str:
    selected_id = f" {_operand(account_id)}" if account_id is not None else ""
    return f"{legion} account add {_operand(tool_id)}{selected_id}{flags}"


def _ssh_target(home: Path, settings: PersonalisationSettings, tool: ToolDescriptor, account: str | None, alias: str, legion: str) -> _deploy.Target | None:
    try:
        return _deploy.inspect(home, settings, alias, [tool.id], account_tool=tool.id)
    except _deploy.EnrolledAliasError as error:
        placed = ResolvedWorker(f"ssh:{alias}", "ssh", alias, error.identity)
        occupied = shared_signin_account(settings, tool, placed, excluding=account)
        if occupied is None:
            raise
        click.echo("\n".join(shared_signin_guidance(tool, occupied.id, legion, alias=alias)))
        return None


def add_account(
    home: Path,
    tool_id: str,
    account: str | None,
    worker: str,
    *,
    yes: bool,
    source: str | None,
    legion: str = "legion",
    approval: str | None = None,
    on_added: Callable[[str], None] | None = None,
    menu: bool = False,
) -> int:
    errors = (*INSTALL_ERRORS, WorkerError, DispatchError, ValueError)
    destination, alias = parse_worker(worker)
    flags = ""
    if alias is not None:
        flags = f" --remote {_operand(alias)}"
    elif destination == "container":
        flags = f" --container {container_name(worker) or 'default'}"
    if source is not None:
        flags += f" --source {_generated.owner_shell_literal(source)}"
    add_command = partial(_add_command, legion, tool_id, flags)
    retry = add_command(account)
    changes = Plan("add", retry_hint=not menu)
    decision = Approval(yes, approval)
    binding: list[str] = []
    try:
        with saved_path():
            tool = _accounts.get_tool(tool_id)
            if alias is None and (reason := placement_refusal(tool, destination)):
                raise LifecycleError(reason)
            settings = _settings_io.load_or_empty(home)
            if (alias is None or any(row.id == alias for row in settings.workers or [])) and (occupied := shared_signin_account(settings, tool, resolve_worker(settings, worker), excluding=account)):
                click.echo("\n".join(shared_signin_guidance(tool, occupied.id, legion, alias=alias)))
                return 1
            if alias is not None:
                if source is not None:
                    raise WorkerError("SSH workers install Legion from the release or main archive.")
                click.echo(f"Checking SSH worker {alias}...", err=True)
                existing = _accounts.ssh_add_target(settings, account, tool.id, alias)
                target = _ssh_target(home, settings, tool, account, alias, legion)
                if target is None:
                    return 1
                account = _accounts.remote_add_plan(home, settings, tool, account, existing, target, changes, binding)
                if changes.steps:
                    changes.summary = "\n".join(sign_in_lines(legion, account))
                retry = add_command(account)
                return decision.apply(changes, retry, binding, errors=errors, remote=True)
            account = account or _accounts.next_id(home, settings, tool_id)
            agent = _accounts.profile_request(home, settings, tool_id, account, worker if destination == "container" else None)
            binding.append(agent.model_dump_json())
            AccountProfilePlanner(changes, home, settings, tool, agent).add_steps(source)
            changes.summary = "\n" + "\n".join(sign_in_lines(legion, account))
            add_notes_step(changes, home)
            added = partial(on_added, account) if on_added is not None and _accounts.find_agent(settings, account) is None else None
            code = decision.apply(changes, add_command(account), binding, errors=errors, on_applied=added)
    except _accounts.OccupiedContainerFolderError as error:
        click.echo(f"{error_line(str(error))} Retry: {add_command(None)}", err=True)
        return 1
    except _accounts.RemoteProvisionError as error:
        click.echo(f"{error_line(str(error))} Retry: {retry}", err=True)
        return 1
    except errors as error:
        choices = isinstance(error, _settings_io.SettingsChoicesError)
        message = error_line(str(error), multiline=choices)
        if alias is None and not choices:
            message += f" Retry: {retry}"
        click.echo(message, err=True)
        return 1
    if code:
        click.echo(f"Retry: {retry}", err=True)
    return code
