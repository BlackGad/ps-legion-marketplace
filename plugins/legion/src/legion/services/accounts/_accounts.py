# Owner accounts: subscription and Foundry add, register, rename, remove and models.

import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from legion.core import _settings_io
from legion.core._apply import Plan, Say, Step
from legion.core._home import (
    full_path,
    owner_path_safe,
    settings_path,
)
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    PersonalisationSettings,
    ToolDescriptor,
    Worker,
    WorkerSystem,
    resolve_worker,
    ssh_selector,
)
from legion.core._validate import load_tool_descriptor, settings_issues
from legion.services.accounts import _launchers
from legion.services.foundry import (
    FoundryRecipe,
    _discovery,
    configure,
    recipe,
)
from legion.services.workers import UNENROLLED, WorkerError, _setup

if TYPE_CHECKING:
    from legion.services.workers._deploy import Target


class AccountError(Exception):
    pass


class RemoteProvisionError(AccountError):
    pass


class OccupiedContainerFolderError(Exception):
    def __init__(self, folder: Path) -> None:
        super().__init__(f"Account folder {folder} is occupied. Choose a fresh ID.")


def get_tool(tool_id: str) -> ToolDescriptor:
    tool = load_tool_descriptor(tool_id)
    if tool is None:
        raise AccountError(f"unknown tool '{tool_id}'")
    return tool


def _check_id(account: str) -> None:
    if not re.fullmatch(NAME_PATTERN, account):
        raise AccountError(f"id '{account}' must match ^{NAME_PATTERN}$")


def find_agent(settings: PersonalisationSettings, account: str, tool: str | None = None) -> Agent | None:
    return next((agent for agent in settings.agents if agent.id == account and (tool is None or agent.tool == tool)), None)


def require_agent(settings: PersonalisationSettings, account: str, tool: str | None = None) -> Agent:
    agent = find_agent(settings, account, tool) or find_agent(settings, account)
    if agent is None:
        raise AccountError(f"unknown account '{account}'")
    worker = resolve_worker(settings, agent.worker)
    if worker.kind != "local":
        raise AccountError(_launchers.nonlocal_refusal(agent, worker.alias))
    return agent


def check_new_id(settings: PersonalisationSettings, account: str) -> None:
    _check_id(account)
    if account == "legion":
        raise AccountError(f"'{account}' is reserved for an owner command")
    if find_agent(settings, account) is not None:
        raise AccountError(f"account '{account}' already exists")
    if _launchers.find_command(account) is not None:
        raise AccountError(f"'{account}' is already a command")


def next_id(home: Path, settings: PersonalisationSettings, tool: str, *, unavailable: Callable[[str], bool] | None = None) -> str:
    number = 1
    while True:
        account = f"{tool}{number}"
        folder = home / ".legion" / "agents" / account
        if find_agent(settings, account) is None and _launchers.find_command(account) is None and not os.path.lexists(folder) and (unavailable is None or not unavailable(account)):
            return account
        number += 1


def new_folder(home: Path, account: str) -> Path:
    folder = full_path(home / ".legion" / "agents" / account)
    if not owner_path_safe(folder, home) or (folder.exists() and (not folder.is_dir() or any(folder.iterdir()))):
        raise AccountError(f"Account folder {folder} already has data; choose a different account id.")
    return folder


def add_subscription(home: Path, account: str, tool_id: str) -> None:
    _check_id(account)
    tool = get_tool(tool_id)
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        check_new_id(settings, account)
        folder = new_folder(home, account)
        if os.path.lexists(folder):
            raise AccountError(f"Account folder {folder} is occupied.")
        agent = Agent.model_construct(id=account, tool=tool_id, config_dir=str(folder))
        _launchers.target(agent, tool, home, registered=False)
        settings.agents.append(agent)
        _settings_io.save_locked(home, settings)
        folder.mkdir(parents=True, exist_ok=True)


def finish_worker_subscription(home: Path, agent: Agent) -> None:
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        if find_agent(settings, agent.id) != agent:
            raise AccountError(f"Account {agent.id} changed.")
        folder = new_folder(home, agent.id)
        _launchers.target(agent, get_tool(agent.tool), home)
        folder.mkdir(parents=True, exist_ok=True)


def profile_request(home: Path, settings: PersonalisationSettings, tool: str, account: str, worker: str | None) -> Agent:
    _check_id(account)
    wanted = resolve_worker(settings, worker)
    existing = find_agent(settings, account)
    if existing is not None:
        if existing.tool != tool or resolve_worker(settings, existing.worker) != wanted or existing.provider is not None:
            raise AccountError(f"account '{account}' already exists with other values")
        return existing
    check_new_id(settings, account)
    folder = home / ".legion" / "agents" / account
    if wanted.kind == "container" and os.path.lexists(folder):
        raise OccupiedContainerFolderError(folder)
    descriptor = get_tool(tool)
    if descriptor.config_env:
        folder = new_folder(home, account)
    elif descriptor.plugin and descriptor.plugin.default_config_dir:
        folder = descriptor.plugin.default_config_dir
    data = {"id": account, "tool": tool, "configDir": str(folder)}
    if worker is not None:
        data["worker"] = worker
    agent = Agent.model_validate(data)
    if not descriptor.config_env:
        issues = settings_issues(settings.model_copy(update={"agents": [*settings.agents, agent]}))
        if issues:
            raise AccountError(issues[0])
    return agent


def check_profile(home: Path, agent: Agent, expected: Agent | None) -> None:
    settings = _settings_io.load_or_empty(home)
    if find_agent(settings, agent.id) != expected or profile_request(home, settings, agent.tool, agent.id, agent.worker) != agent:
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


def _remote_account_state(alias: str, system: WorkerSystem, identity: str | None, name: str, tool: str) -> str:
    reply = _setup.ask_json(alias, system, "account", identity or UNENROLLED, name, step="checking the worker account")
    state = reply.get("state")
    worker_tool = reply.get("tool")
    if state == "absent":
        if worker_tool is None:
            return "absent"
        return "incomplete" if worker_tool == tool else "mismatch"
    if state in ("ok", "mismatch"):
        return "ok" if state == "ok" and reply.get("tool") == tool else "mismatch"
    raise WorkerError(f"worker {alias}: the worker gave an answer this Legion does not understand.")


def ssh_add_target(settings: PersonalisationSettings, account: str | None, tool: str, alias: str) -> Agent | None:
    if account is None:
        return None
    _check_id(account)
    existing = find_agent(settings, account)
    if existing is None or existing.tool != tool or resolve_worker(settings, existing.worker).alias != alias:
        check_new_id(settings, account)
    return existing


def _check_ssh_binding(settings: PersonalisationSettings, name: str, existing: Agent | None, alias: str, enrollment: Worker | None) -> None:
    if find_agent(settings, name) != existing or _setup.enrolled_worker(settings, alias) != enrollment:
        raise AccountError(f"account {name} or worker {alias} changed; preview add again.")
    if existing is None:
        check_new_id(settings, name)


def _create_remote_account(alias: str, system: WorkerSystem, identity: str, name: str, tool: str) -> bool:
    try:
        lines = _setup.ask(alias, system, "account-add", identity, name, tool, step="preparing the worker account", timeout=_setup.PROVISION_SECONDS).splitlines()
    except _setup.WorkerConnectionError as error:
        raise AccountError(f"{error} The worker may still be finishing account {name}; run the same command again with account {name}.") from None
    if b"added" in lines:
        return True
    if f"skip: account {name} (already done)".encode() not in lines:
        raise AccountError(f"account {name} on {alias} changed; preview add again.")
    return False


def _interrupted_account(settings: PersonalisationSettings, alias: str, system: WorkerSystem, identity: str | None, tool: str) -> str | None:
    reply = _setup.ask_json(alias, system, "accounts", identity or UNENROLLED, tool, step="looking for worker accounts").get("accounts")
    if not isinstance(reply, list) or not all(isinstance(name, str) and re.fullmatch(NAME_PATTERN, name) for name in reply):
        raise WorkerError(f"worker {alias}: the worker gave an answer this Legion does not understand.")
    for name in sorted(reply):
        try:
            check_new_id(settings, name)
        except AccountError:
            continue
        return name
    return None


def remote_add_plan(home: Path, settings: PersonalisationSettings, tool: ToolDescriptor, account: str | None, existing: Agent | None, target: "Target", changes: Plan, binding: list[str]) -> str:
    alias = target.alias
    system, identity = target.probe.system, target.before.identity
    can_lookup = target.before.version is not None and target.protocol == int(_setup.PROTOCOL)
    prepare = target.needs_prepare(tool.id)

    def lookup(name: str) -> str:
        try:
            return _remote_account_state(alias, system, identity, name, tool.id)
        except _setup.WorkerProgramMissingError:
            if prepare:
                return "unknown"
            raise

    interrupted = _interrupted_account(settings, alias, system, identity, tool.id) if account is None and can_lookup else None
    name = account or interrupted or next_id(home, settings, tool.id, unavailable=lambda candidate: can_lookup and lookup(candidate) != "absent")
    before = "unknown" if not can_lookup else lookup(name) if account or interrupted else "absent"
    mismatch = f"account {name} on {alias} is not a stock {tool.id} account in its own folder; choose another id."
    if before == "mismatch":
        raise AccountError(mismatch)
    tool_name = tool.title
    changes.notices.append(f"Add {tool_name} account {name} on SSH worker {alias} ({system}).")
    binding.extend(target.binding())
    binding.extend([identity or "", existing.model_dump_json() if existing else "", before])

    if not prepare and existing is not None and before == "ok":
        changes.summary = f"skip: account {name} (already done)"
        return name

    lines = []
    if prepare:
        changes.notices.extend(_setup.PREPARATION_NOTICES)
        lines.append(target.line())
    else:
        changes.notices.append(_setup.DISPATCH_PAUSE_NOTICE)
    description = f"the {tool_name} account {name} on {alias}"
    account_plan = {
        "ok": f"The account {name} on {alias} is ready.",
        "incomplete": f"Finish {description} with its Legion plugin.",
        "absent": f"Create {description} with its Legion plugin.",
        "unknown": f"Set up {description} with its Legion plugin.",
    }
    registration = " Register the account on this machine." if existing is None else ""
    lines.append(account_plan[before] + registration)

    def record_account(after: _setup.Hello, enrollment: Worker | None, say: Say) -> None:
        assert after.identity is not None
        state = _remote_account_state(alias, system, after.identity, name, tool.id)
        if state == "mismatch" or (before != "unknown" and state != before):
            raise AccountError(mismatch)
        try:
            if (existing is None or state != "ok") and _create_remote_account(alias, system, after.identity, name, tool.id):
                say(f"created: account {name} on {alias} (Legion plugin {after.version})")
            with _settings_io.writer(home, require_existing=False):
                current = _settings_io.load_or_empty(home)
                _check_ssh_binding(current, name, existing, alias, enrollment)
                if _remote_account_state(alias, system, after.identity, name, tool.id) != "ok":
                    raise AccountError(mismatch)
                if existing is None:
                    current.agents.append(Agent.model_validate({"id": name, "tool": tool.id, "worker": ssh_selector(alias)}))
                    _settings_io.save_locked(home, current)
                    say(f"recorded: account {name} on this machine")
        except (AccountError, WorkerError, _settings_io.SettingsError, OSError) as error:
            raise RemoteProvisionError(str(error)) from None

    def provision(say: Say) -> str:
        with target.locked(home, [tool.id], say, account_tool=tool.id):
            _check_ssh_binding(_settings_io.load_or_empty(home), name, existing, alias, target.record)
            if can_lookup and lookup(name) != before:
                raise AccountError(f"account {name} on {alias} changed; preview add again.")
            prepared = target.prepare(home, say) if prepare else None
            hello = prepared.hello if prepared else target.before
            enrollment = prepared.record if prepared else target.record
            record_account(hello, enrollment, say)
        return "verified"

    changes.steps.append(Step("\n".join(lines), name, settings_path(home).parent, provision))
    return name


def prepare_foundry(
    home: Path, account: str, tool_id: str, endpoint: str, names: list[str], default: Optional[str], aliases: Optional[list[str]], use_standard: bool, list_only: bool
) -> list[str] | Callable[[], list[str]]:
    _check_id(account)
    tool = get_tool(tool_id)
    if tool.foundry is None:
        raise AccountError(f"tool '{tool_id}' does not support Foundry")
    foundry = recipe(tool.id)
    endpoint = _discovery.endpoint_url(endpoint)
    before = _settings_io.load_or_empty(home)
    existing = find_agent(before, account)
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
            _save_foundry_locked(home, settings, agent, foundry)
        return [f"Start it with 'legion --account {account}'; it signs in to Azure through az when needed."]

    return save


def _save_foundry_locked(home: Path, settings: PersonalisationSettings, agent: Agent, foundry: FoundryRecipe) -> None:
    issues = settings_issues(settings)
    if issues:
        raise _settings_io.SettingsError("; ".join(issues))
    configure(agent, home, foundry)
    _settings_io.save_locked(home, settings)


def models(home: Path, account: str, names: list[str], default: Optional[str], aliases: Optional[list[str]], use_standard: bool, list_only: bool) -> list[str]:
    settings = _settings_io.load(home)
    agent = find_agent(settings, account)
    if agent is None:
        raise AccountError(f"unknown account '{account}'")
    if agent.provider is None or agent.provider.kind != "foundry":
        raise AccountError(f"account '{account}' is not a Foundry agent")
    tool = get_tool(agent.tool)
    foundry = recipe(tool.id)
    discovery = _discovery.discover(agent.provider.endpoint, tool)
    if list_only:
        return [_discovery.listing(discovery, agent.provider.deployments).model_dump_json(indent=2)]
    discovered_endpoint = agent.provider.endpoint
    discovered_tool = agent.tool
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        agent = find_agent(settings, account)
        if agent is None or agent.provider is None or agent.provider.kind != "foundry":
            raise AccountError(f"unknown account '{account}'")
        if agent.provider.endpoint != discovered_endpoint or agent.tool != discovered_tool:
            raise AccountError(f"account '{account}' changed during discovery; run the command again")
        provider = _discovery.provider_block(agent.provider.endpoint, tool, names, default, aliases, discovery, agent.provider, use_standard)
        if agent.provider == provider:
            return [f"skip: models {account} (already done)"]
        agent.provider = provider
        _save_foundry_locked(home, settings, agent, foundry)
    return []


def rename(home: Path, account: str, new_id: str) -> list[str]:
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        old = find_agent(settings, account)
        if old is None and find_agent(settings, new_id) is not None:
            return [f"skip: account rename {account} to {new_id} (already done)"]
        check_new_id(settings, new_id)
        if old is None:
            raise AccountError(f"unknown account '{account}'")
        if resolve_worker(settings, old.worker).kind == "ssh":
            raise AccountError("remote accounts cannot be renamed yet; remove and add it again.")
        old.id = new_id
        _settings_io.save_locked(home, settings)
    if not get_tool(old.tool).config_env:
        return [f"Renamed {account} to {new_id}."]
    return [f"Config folder kept at {old.config_dir}; rename it yourself only if you want to."]
