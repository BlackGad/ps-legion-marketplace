# Add an account on this machine, in a container or on an SSH worker.

import re
from dataclasses import dataclass
from pathlib import Path

import click

from legion.core import _generated, _settings_io
from legion.core._apply import Plan
from legion.core._output import error_line, sign_in_lines
from legion.core._settings_models import NAME_PATTERN, container_name, parse_worker
from legion.core._validate import placement_refusal
from legion.services.accounts import _accounts
from legion.services.dispatch import DispatchError
from legion.services.lifecycle._account_profile import AccountProfilePlanner
from legion.services.lifecycle._approval import apply_approved
from legion.services.lifecycle._errors import INSTALL_ERRORS, LifecycleError
from legion.services.lifecycle._home_files import add_notes_step
from legion.services.lifecycle._saved_path import saved_path
from legion.services.workers import WorkerError, _deploy


# The command that adds this account again, for retry and approval lines.
@dataclass(frozen=True)
class AddCommand:
    legion: str
    tool_id: str
    worker: str
    source: str | None

    def line(self, account_id: str | None) -> str:
        destination, alias = parse_worker(self.worker)
        flags = ""
        if alias is not None:
            flags = f" --remote {_operand(alias)}"
        elif destination == "container":
            flags = f" --container {container_name(self.worker) or 'default'}"
        if self.source is not None:
            flags += f" --source {_generated.owner_shell_literal(self.source)}"
        selected_id = f" {_operand(account_id)}" if account_id is not None else ""
        return f"{self.legion} account add {_operand(self.tool_id)}{selected_id}{flags}"


def _operand(value: str) -> str:
    return value if re.fullmatch(NAME_PATTERN, value) else _generated.owner_shell_literal(value)


def add_account(home: Path, tool_id: str, account: str | None, worker: str, *, yes: bool, source: str | None, legion: str = "legion", approval: str | None = None) -> int:
    errors = (*INSTALL_ERRORS, WorkerError, DispatchError, ValueError)
    command = AddCommand(legion, tool_id, worker, source)
    destination, alias = parse_worker(worker)
    retry = command.line(account)
    changes = Plan("add")
    binding: list[str] = []
    try:
        with saved_path():
            tool = _accounts.get_tool(tool_id)
            if alias is None and (reason := placement_refusal(tool, destination)):
                raise LifecycleError(reason)
            settings = _settings_io.load_or_empty(home)
            if alias is not None:
                if source is not None:
                    raise WorkerError("SSH workers install Legion from the release or main archive.")
                click.echo(f"Checking SSH worker {alias}...", err=True)
                existing = _accounts.ssh_add_target(settings, account, tool.id, alias)
                target = _deploy.inspect(home, settings, alias, [tool.id], account_tool=tool.id)
                account = _accounts.remote_add_plan(home, settings, tool, account, existing, target, changes, binding)
                if changes.steps:
                    changes.summary = "\n".join(sign_in_lines(legion, account))
                retry = command.line(account)
                return apply_approved(changes, retry, binding, yes=yes, approval=approval, errors=errors, remote=True)
            account = account or _accounts.next_id(home, settings, tool_id)
            agent = _accounts.profile_request(home, settings, tool_id, account, worker if destination == "container" else None)
            binding.append(agent.model_dump_json())
            AccountProfilePlanner(changes, home, settings, tool, agent).add_steps(source)
            changes.summary = "\n" + "\n".join(sign_in_lines(legion, account))
            add_notes_step(changes, home)
            code = apply_approved(changes, command.line(account), binding, yes=yes, approval=approval, errors=errors)
    except _accounts.OccupiedContainerFolderError as error:
        click.echo(f"{error_line(str(error))} Retry: {command.line(None)}", err=True)
        return 1
    except _accounts.RemoteProvisionError as error:
        click.echo(f"{error_line(str(error))} Retry: {retry}", err=True)
        return 1
    except errors as error:
        message = error_line(str(error))
        if alias is None:
            message += f" Retry: {retry}"
        click.echo(message, err=True)
        return 1
    if code:
        click.echo(f"Retry: {retry}", err=True)
    return code
