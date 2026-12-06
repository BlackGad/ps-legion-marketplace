# Owner accounts: subscription and Foundry add, register, rename, remove and models.

import os
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Optional

from legion.core import _settings_io
from legion.services.accounts import _launchers
from legion.core._generated import shell_literal
from legion.core._home import (
    full_path,
    home_path,
    owner_path_safe,
    settings_path,
)
from legion.core._run import display_command
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    PersonalisationSettings,
    ToolDescriptor,
    Worker,
)
from legion.core._validate import REMOTE_TOOLS, load_descriptors, settings_issues
from legion.services.accounts._reading_files import change_account_reading
from legion.services.foundry import RECIPES, _discovery, recipe
from legion.services.workers import WorkerError, _setup

POSIX = os.name != "nt"


class AccountError(Exception):
    pass


def get_tool(tool_id: str) -> ToolDescriptor:
    matches = [descriptor for descriptor in load_descriptors(ToolDescriptor, "tool.json") if descriptor.id == tool_id]
    if not matches:
        raise AccountError(f"unknown tool '{tool_id}'")
    return matches[0]


def _check_id(account: str) -> None:
    if not re.fullmatch(NAME_PATTERN, account):
        raise AccountError(f"id '{account}' must match ^{NAME_PATTERN}$")


def _find(settings: PersonalisationSettings, account: str) -> Optional[Agent]:
    matches = [agent for agent in settings.agents if agent.id == account]
    return matches[0] if matches else None


def check_new_id(settings: PersonalisationSettings, account: str) -> None:
    _check_id(account)
    if account == "legion":
        raise AccountError(f"'{account}' is reserved for an owner command")
    if _find(settings, account) is not None:
        raise AccountError(f"account '{account}' already exists")
    if _launchers.find_command(account) is not None:
        raise AccountError(f"'{account}' is already a command")


# The owner names a file, or a command on PATH.
def _resolve_command(text: str, account: str, home: Path) -> Path:
    expanded = home_path(text, home)
    if full_path(expanded).is_file():
        command = full_path(expanded)
    else:
        found = shutil.which(str(expanded))
        if found is None:
            raise AccountError(f"target needed: {account}; ask the owner for an existing executable")
        command = full_path(Path(found))
    if POSIX and command.suffix.lower() != ".ps1" and not os.access(command, os.X_OK):
        raise AccountError(f"target is not executable: {command}")
    return command


def next_id(home: Path, settings: PersonalisationSettings, tool: str) -> str:
    number = 1
    while True:
        account = f"{tool}{number}"
        folder = home / ".legion" / "agents" / account
        if _find(settings, account) is None and _launchers.find_command(account) is None and not os.path.lexists(folder):
            return account
        number += 1


def new_folder(home: Path, account: str) -> Path:
    folder = full_path(home / ".legion" / "agents" / account)
    if not owner_path_safe(folder, home) or (folder.exists() and (not folder.is_dir() or any(folder.iterdir()))):
        raise AccountError(f"Account folder {folder} already has data; choose a different account id.")
    return folder


# The command is stored only when it is not the tool's stock command, which a launch finds on its own.
def _stored_command(command: Optional[Path], tool: ToolDescriptor) -> Optional[str]:
    if command is None or _launchers.is_stock(command, tool):
        return None
    return str(command)


# The command the owner runs once to log in: the account's tool started on its own folder, without legion.
# Windows shows PowerShell, whose single-quoted text doubles a quote; other systems show a POSIX shell.
def login_command(tool: ToolDescriptor, folder: Path, command: Optional[str], home: Path) -> str:
    program = str(full_path(home_path(command, home))) if command is not None else tool.command
    if sys.platform == "win32":
        start = "& '" + program.replace("'", "''") + "'" if command is not None else program
        return f"$env:{tool.config_env}='" + str(folder).replace("'", "''") + f"'; {start}"
    return f"{tool.config_env}={shell_literal(str(folder))} {display_command([program])}"


def _ensure_config_folder(folder: Path) -> list[str]:
    if folder.is_dir():
        return []
    folder.mkdir(parents=True, exist_ok=True)
    return [f"created: config folder {folder}"]


# An account made earlier: a given command replaces the stored one, and a missing config folder is made again.
def _repair(settings: PersonalisationSettings, existing: Agent, tool: ToolDescriptor, command: Optional[Path], folder: Path, home: Path) -> list[str]:
    settings_changed = False
    if command is not None:
        wanted = _stored_command(command, tool)
        settings_changed = existing.command != wanted
        existing.command = wanted
    _launchers.target(existing, tool, home)
    if settings_changed:
        _settings_io.save_locked(home, settings)
    lines = _ensure_config_folder(folder)
    if settings_changed:
        lines.append(f"wrote: command of account {existing.id}")
    return lines or [f"skip: account {existing.id} (already done)"]


def add_subscription(home: Path, account: str, tool_id: str) -> list[str]:
    _check_id(account)
    tool = get_tool(tool_id)
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        existing = _find(settings, account)
        if existing is not None and existing.provider is None and existing.worker is None and existing.tool == tool_id:
            return _repair(settings, existing, tool, None, full_path(home_path(existing.config_dir, home)), home)
        check_new_id(settings, account)
        folder = new_folder(home, account)
        agent = Agent.model_construct(id=account, tool=tool_id, config_dir=str(folder))
        _launchers.target(agent, tool, home)
        folder.mkdir(parents=True, exist_ok=True)
        settings.agents.append(agent)
        _settings_io.save_locked(home, settings)
    return [f"Log in once: {login_command(tool, folder, None, home)}"]


def add_remote(home: Path, account: str, tool_id: str, worker: str, yes: bool) -> list[str]:
    # The account lives on the worker in its own folder; this host records only which worker holds it.
    _check_id(account)
    tool = get_tool(tool_id)
    if tool_id not in REMOTE_TOOLS:
        raise AccountError(f"{tool.id.capitalize()} runs on this machine only for now.")
    sign_in = f"Sign in on {worker}: legion worker signin {worker} --account {account}"
    try:
        settings = _settings_io.load_or_empty(home)
        entry = _setup.require_recorded(settings, worker)
        existing = _find(settings, account)
        if existing is not None and existing.worker == worker and existing.tool == tool_id:
            return [f"skip: account {account} (already done)", sign_in]
        check_new_id(settings, account)
        state = _setup.ask_json(worker, "account", entry.identity, account)
        if state.get("state") == "ok" and state.get("tool") == tool_id:
            plan = [f"record account {account} on worker {worker}"]
        elif state.get("state") == "absent":
            plan = [f"add account {account} on worker {worker}", f"record account {account} on worker {worker}"]
        else:
            raise AccountError(f"account {account} on {worker} is not a stock {tool_id} account in its own folder; choose another id.")
        if not yes:
            return [*plan, "Nothing changed. Run again with --yes to apply."]
        if state.get("state") == "absent":
            _setup.ask(worker, "account-add", entry.identity, account, tool_id)
            checked = _setup.ask_json(worker, "account", entry.identity, account)
            if checked.get("state") != "ok" or checked.get("tool") != tool_id:
                raise AccountError(f"account {account} on {worker} is not a stock {tool_id} account in its own folder; choose another id.")
        with _settings_io.writer(home, require_existing=False):
            settings = _settings_io.load_or_empty(home)
            check_new_id(settings, account)
            settings.agents.append(Agent.model_validate({"id": account, "tool": tool_id, "worker": worker}))
            _settings_io.save_locked(home, settings)
    except WorkerError as error:
        raise AccountError(str(error)) from None
    return [f"wrote: account {account} on worker {worker}", sign_in]


def configure_subscription(home: Path, account: str, tool_id: str, command: str | None) -> list[str]:
    tool = get_tool(tool_id)
    if not settings_path(home).is_file():
        raise AccountError(f"Unknown account '{account}'. Create it with legion add {tool_id}.")
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        existing = _find(settings, account)
        if existing is None:
            raise AccountError(f"Unknown account '{account}'. Create it with legion add {tool_id}.")
        if existing.tool != tool_id or existing.provider is not None or existing.worker is not None:
            raise AccountError(f"account '{account}' already exists with other values")
        real = _resolve_command(command, account, home) if command is not None else None
        return _repair(settings, existing, tool, real, full_path(home_path(existing.config_dir, home)), home)


def add_foundry(home: Path, account: str, tool_id: str, endpoint: str, names: list[str], default: Optional[str], aliases: Optional[list[str]], use_standard: bool, list_only: bool) -> list[str]:
    change = prepare_foundry(home, account, tool_id, endpoint, names, default, aliases, use_standard, list_only)
    return change if isinstance(change, list) else change()


def prepare_foundry(
    home: Path, account: str, tool_id: str, endpoint: str, names: list[str], default: Optional[str], aliases: Optional[list[str]], use_standard: bool, list_only: bool
) -> list[str] | Callable[[], list[str]]:
    _check_id(account)
    tool = get_tool(tool_id)
    if tool.foundry is None or tool_id not in RECIPES:
        raise AccountError(f"tool '{tool_id}' does not support Foundry")
    endpoint = _discovery.endpoint_url(endpoint)
    before = _settings_io.load_or_empty(home)
    existing = _find(before, account)
    if not list_only and existing and existing.tool == tool_id and existing.provider and existing.provider.kind == "foundry" and existing.provider.endpoint == endpoint:
        return [f"skip: account {account} (already done)"]
    if not list_only:
        check_new_id(before, account)
        new_folder(home, account)
    discovery = _discovery.discover(endpoint, tool)
    if list_only:
        return [_discovery.listing(discovery, []).model_dump_json(indent=2)]
    provider = _discovery.provider_block(endpoint, tool, names, default, aliases, discovery, use_standard=use_standard)

    def save() -> list[str]:
        with _settings_io.writer(home, require_existing=False):
            settings = _settings_io.load_or_empty(home)
            check_new_id(settings, account)
            folder = new_folder(home, account)
            folder.mkdir(parents=True, exist_ok=True)
            agent = Agent.model_validate({"id": account, "tool": tool_id, "configDir": str(folder), "provider": provider.model_dump(by_alias=True, exclude_none=True)})
            settings.agents.append(agent)
            _save_foundry_locked(home, settings, agent)
        return [f"Start it with 'legion --account {account}'; it signs in to Azure through az when needed."]

    return save


def _save_foundry_locked(home: Path, settings: PersonalisationSettings, agent: Agent) -> None:
    issues = settings_issues(settings)
    if issues:
        raise _settings_io.SettingsError("; ".join(issues))
    recipe(agent).configure(agent, home)
    _settings_io.save_locked(home, settings)


def models(home: Path, account: str, names: list[str], default: Optional[str], aliases: Optional[list[str]], use_standard: bool, list_only: bool) -> list[str]:
    settings = _settings_io.load(home)
    agent = _find(settings, account)
    if agent is None:
        raise AccountError(f"unknown account '{account}'")
    if agent.provider is None or agent.provider.kind != "foundry":
        raise AccountError(f"account '{account}' is not a Foundry agent")
    tool = get_tool(agent.tool)
    discovery = _discovery.discover(agent.provider.endpoint, tool)
    if list_only:
        return [_discovery.listing(discovery, agent.provider.deployments).model_dump_json(indent=2)]
    discovered_endpoint = agent.provider.endpoint
    discovered_tool = agent.tool
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        agent = _find(settings, account)
        if agent is None or agent.provider is None or agent.provider.kind != "foundry":
            raise AccountError(f"unknown account '{account}'")
        if agent.provider.endpoint != discovered_endpoint or agent.tool != discovered_tool:
            raise AccountError(f"account '{account}' changed during discovery; run the command again")
        provider = _discovery.provider_block(agent.provider.endpoint, tool, names, default, aliases, discovery, agent.provider, use_standard)
        if agent.provider == provider:
            return [f"skip: models {account} (no changes)"]
        agent.provider = provider
        _save_foundry_locked(home, settings, agent)
    return []


def rename(home: Path, account: str, new_id: str) -> list[str]:
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        old = _find(settings, account)
        if old is None and _find(settings, new_id) is not None:
            return [f"skip: account rename {account} to {new_id} (already done)"]
        check_new_id(settings, new_id)
        if old is None:
            raise AccountError(f"unknown account '{account}'")
        if old.worker is not None:
            raise AccountError("remote accounts cannot be renamed yet; remove and add it again.")
        old.id = new_id
        with change_account_reading(home, account, new_id):
            _settings_io.save_locked(home, settings)
    return [f"Config folder kept at {old.config_dir}; rename it yourself only if you want to."]


def remove(home: Path, account: str) -> list[str]:
    with _settings_io.writer(home):
        settings = _settings_io.load_unchecked(home)
        agent = _find(settings, account)
        if agent is None:
            return [f"skip: account remove {account} (already done)"]
        if agent.worker is not None:
            worker = _setup.recorded(settings, agent.worker)
        else:
            settings.agents = [other for other in settings.agents if other.id != account]
            with change_account_reading(home, account):
                _settings_io.save_locked(home, settings)
            return [f"Config folder kept at {agent.config_dir}."]
    return _remove_remote(home, account, agent.worker, worker)


def _remove_remote(home: Path, account: str, name: str, worker: Worker | None) -> list[str]:
    # Dispatch imports the accounts, so the journal is imported only here.
    from legion.services.dispatch import _journal

    unsettled = _journal.unsettled(home, account=account)
    if unsettled:
        raise AccountError(f"account {account} has runs to settle on {name}: {', '.join(unsettled)}.")
    line = f"Config folder kept on worker {name}."
    try:
        if worker is None:
            raise WorkerError("the worker is not set up")
        _setup.ask(name, "account-remove", worker.identity, account)
    except WorkerError:
        line = f"account {account} is still set up on {name}; remove it there yourself if you no longer need it."
    with _settings_io.writer(home):
        settings = _settings_io.load_unchecked(home)
        settings.agents = [other for other in settings.agents if other.id != account]
        _settings_io.save_locked(home, settings)
    return [line]
