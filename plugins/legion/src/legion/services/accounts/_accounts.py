# Owner accounts: subscription and Foundry add, register, rename, remove and models.

import os
import re
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Optional

from legion.core import _settings_io
from legion.core._apply import Plan, Say, Step
from legion.services.accounts import _launchers
from legion.core._generated import owner_shell_literal, shell_literal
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
    resolve_worker,
    ssh_selector,
)
from legion.core._validate import load_descriptors, settings_issues
from legion.services.foundry import RECIPES, _discovery, recipe
from legion.services.workers import UNENROLLED, WorkerError, _setup

POSIX = os.name != "nt"


class AccountError(Exception):
    pass


class OccupiedContainerFolderError(Exception):
    def __init__(self, folder: Path, fresh_id: str) -> None:
        super().__init__(f"Account folder {folder} is occupied. Choose a fresh ID.")
        self.fresh_id = fresh_id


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


def next_id(home: Path, settings: PersonalisationSettings, tool: str, *, unavailable: Callable[[str], bool] | None = None) -> str:
    number = 1
    while True:
        account = f"{tool}{number}"
        folder = home / ".legion" / "agents" / account
        if _find(settings, account) is None and _launchers.find_command(account) is None and not os.path.lexists(folder) and (unavailable is None or not unavailable(account)):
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
def login_command(tool: ToolDescriptor, folder: Path, command: Optional[str], home: Path) -> str:
    program = str(full_path(home_path(command, home))) if command is not None else tool.command
    if sys.platform == "win32":
        start = f"& {owner_shell_literal(program)}" if command is not None else program
        return f"$env:{tool.config_env}={owner_shell_literal(str(folder))}; {start}"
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


def add_subscription(home: Path, account: str, tool_id: str, *, expect_new: bool = False) -> list[str]:
    _check_id(account)
    tool = get_tool(tool_id)
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        existing = _find(settings, account)
        if not expect_new and existing is not None and existing.provider is None and resolve_worker(settings, existing.worker).kind == "local" and existing.tool == tool_id:
            return _repair(settings, existing, tool, None, full_path(home_path(existing.config_dir, home)), home)
        check_new_id(settings, account)
        folder = new_folder(home, account)
        if expect_new and os.path.lexists(folder):
            raise AccountError(f"Account folder {folder} is occupied.")
        agent = Agent.model_construct(id=account, tool=tool_id, config_dir=str(folder))
        _launchers.target(agent, tool, home)
        settings.agents.append(agent)
        _settings_io.save_locked(home, settings)
        _ensure_config_folder(folder)
    return [f"Log in once: {login_command(tool, folder, None, home)}"]


def finish_worker_subscription(home: Path, agent: Agent) -> None:
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        if _find(settings, agent.id) != agent:
            raise AccountError(f"Account {agent.id} changed.")
        folder = new_folder(home, agent.id)
        _repair(settings, agent, get_tool(agent.tool), None, folder, home)


def profile_request(home: Path, settings: PersonalisationSettings, tool: str, account: str, worker: str | None) -> Agent:
    _check_id(account)
    wanted = resolve_worker(settings, worker).kind
    existing = _find(settings, account)
    if existing is not None:
        if existing.tool != tool or resolve_worker(settings, existing.worker).kind != wanted or existing.provider is not None:
            raise AccountError(f"account '{account}' already exists with other values")
        return existing
    check_new_id(settings, account)
    folder = home / ".legion" / "agents" / account
    if wanted == "container" and os.path.lexists(folder):
        raise OccupiedContainerFolderError(folder, next_id(home, settings, tool))
    data = {"id": account, "tool": tool, "configDir": str(new_folder(home, account))}
    if worker is not None:
        data["worker"] = worker
    return Agent.model_validate(data)


def check_profile(home: Path, agent: Agent, expected: Agent | None) -> None:
    settings = _settings_io.load_or_empty(home)
    if _find(settings, agent.id) != expected or profile_request(home, settings, agent.tool, agent.id, agent.worker) != agent:
        raise AccountError(f"account {agent.id} changed; preview add again.")


def record_profile(home: Path, agent: Agent, expected: Agent | None, before_record: Callable[[], None], *, after_record: Callable[[], None] | None = None) -> None:
    with _settings_io.writer(home, require_existing=False):
        check_profile(home, agent, expected)
        before_record()
        if expected is None:
            settings = _settings_io.load_or_empty(home)
            settings.agents.append(agent)
            _settings_io.save_locked(home, settings)
        if after_record is not None:
            after_record()


def _remote_account_state(alias: str, identity: str | None, name: str, tool: str) -> str:
    reply = _setup.ask_json(alias, "account", identity or UNENROLLED, name)
    state = reply.get("state")
    worker_tool = reply.get("tool")
    if state == "absent":
        if worker_tool is None:
            return "absent"
        return "incomplete" if worker_tool == tool else "mismatch"
    if state in ("ok", "mismatch"):
        return "ok" if state == "ok" and reply.get("tool") == tool else "mismatch"
    raise WorkerError(f"worker {alias}: the worker gave an answer this Legion does not understand.")


def _remote_id_is_occupied(alias: str, identity: str | None, name: str, tool: str) -> bool:
    try:
        return _remote_account_state(alias, identity, name, tool) != "absent"
    except _setup.WorkerProgramMissingError:
        return True  # Only a recorded account can require a program during this lookup.


def _ssh_add_target(settings: PersonalisationSettings, account: str | None, tool: str, alias: str) -> Agent | None:
    if account is None:
        return None
    _check_id(account)
    existing = _find(settings, account)
    if existing is None or existing.tool != tool or resolve_worker(settings, existing.worker).alias != alias:
        check_new_id(settings, account)
    return existing


def _check_ssh_binding(settings: PersonalisationSettings, name: str, existing: Agent | None, alias: str, enrollment: str | None) -> None:
    if _find(settings, name) != existing or _setup.enrolled_identity(settings, alias) != enrollment:
        raise AccountError(f"account {name} or worker {alias} changed; preview add again.")
    if existing is None:
        check_new_id(settings, name)


def _check_remote_account(alias: str, identity: str | None, name: str, tool: str, expected: str) -> None:
    if _remote_account_state(alias, identity, name, tool) != expected:
        raise AccountError(f"account {name} on {alias} changed; preview add again.")


def _create_remote_account(alias: str, identity: str, name: str, tool: str) -> None:
    result = _setup.ask(alias, "account-add", identity, name, tool)
    if result.strip() != b"added":
        raise AccountError(f"account {name} on {alias} changed; preview add again.")


def remote_add_plan(home: Path, settings: PersonalisationSettings, tool: ToolDescriptor, account: str | None, alias: str, changes: Plan, binding: list[str]) -> str:
    selector = ssh_selector(alias)
    existing = _ssh_add_target(settings, account, tool.id, alias)
    enrollment = _setup.enrolled_identity(settings, alias)
    identity = _setup.check_identity(settings, alias)
    binding.extend([identity or "", existing.model_dump_json() if existing else ""])

    if account is None:
        name = next_id(home, settings, tool.id, unavailable=lambda candidate: _remote_id_is_occupied(alias, identity, candidate, tool.id))
        before = "absent"
    else:
        name = account
        before = _remote_account_state(alias, identity, name, tool.id)
    changes.notices.append(f"Add {tool.id.capitalize()} account {name} on SSH worker {alias}.")
    binding.append(before)
    needs_folder = before in ("absent", "incomplete")
    mismatch = f"account {name} on {alias} is not a stock {tool.id} account in its own folder; choose another id."
    if before == "mismatch":
        raise AccountError(mismatch)
    changes.summary = f"Sign in: legion worker signin {selector} --account {name}"
    if existing is not None and not needs_folder:
        changes.notices.append(f"skip: account {name} (already done)")
        return name

    def check_target() -> None:
        current = _settings_io.load_or_empty(home)
        _check_ssh_binding(current, name, existing, alias, enrollment)
        if _setup.check_identity(current, alias) != identity:
            raise AccountError(f"worker {alias} changed; preview add again.")
        _check_remote_account(alias, identity, name, tool.id, before)

    def enroll(say: Say) -> str:
        nonlocal identity, enrollment
        check_target()
        verified = _setup.enroll(alias, identity)
        _check_remote_account(alias, verified, name, tool.id, before)
        with _settings_io.writer(home, require_existing=False):
            current = _settings_io.load_or_empty(home)
            _check_ssh_binding(current, name, existing, alias, enrollment)
            enrollment = verified
            current.workers = [*(current.workers or []), Worker(id=alias, identity=verified)]
            _settings_io.save_locked(home, current)
        identity = verified
        say(f"enrolled: worker {alias}")
        return "enrolled"

    def provision(say: Say) -> str:
        check_target()
        assert identity is not None
        if needs_folder:
            _create_remote_account(alias, identity, name, tool.id)
            say(f"created: account {name} on {alias}")
        with _settings_io.writer(home, require_existing=False):
            current = _settings_io.load_or_empty(home)
            _check_ssh_binding(current, name, existing, alias, enrollment)
            if _remote_account_state(alias, identity, name, tool.id) != "ok":
                raise AccountError(mismatch)
            if existing is None:
                current.agents.append(Agent.model_validate({"id": name, "tool": tool.id, "worker": selector}))
                _settings_io.save_locked(home, current)
                say(f"recorded: account {name} on this machine")
        return "verified"

    file = settings_path(home)
    if enrollment is None:
        line = f"Enroll {alias} using its verified SSH connection."
        if not file.is_file():
            line += f" Create settings in {file}."
        changes.steps.append(Step(line, alias, file.parent, enroll))
    action = f"Create and verify {name} on {alias}." if needs_folder else f"Use the existing {tool.id.capitalize()} account {name} on {alias}."
    if existing is None:
        action += f" Record {name} on this machine."
    changes.steps.append(Step(action, name, file.parent, provision))
    return name


def configure_subscription(home: Path, account: str, tool_id: str, command: str | None) -> list[str]:
    tool = get_tool(tool_id)
    if not settings_path(home).is_file():
        raise AccountError(f"Unknown account '{account}'. Create it with legion add {tool_id}.")
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        existing = _find(settings, account)
        if existing is None:
            raise AccountError(f"Unknown account '{account}'. Create it with legion add {tool_id}.")
        if existing.tool != tool_id or existing.provider is not None or resolve_worker(settings, existing.worker).kind != "local":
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
        if resolve_worker(settings, old.worker).kind == "ssh":
            raise AccountError("remote accounts cannot be renamed yet; remove and add it again.")
        old.id = new_id
        _settings_io.save_locked(home, settings)
    return [f"Config folder kept at {old.config_dir}; rename it yourself only if you want to."]
