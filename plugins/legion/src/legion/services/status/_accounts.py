from pathlib import Path


from legion.core._plugin import DEFAULT_SOURCE
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ToolDescriptor,
    placement,
    ssh_alias,
)
from legion.services.dispatch._security import SecurityError, container_folder, login_file_present
from legion.services.installation import _tool_install
from legion.services.lifecycle import _targets
from legion.services.lifecycle._catalog import load_catalog

from legion.services.status._models import AccountStatus, OutlanderStatus


def _container_login_file(home: Path, agent: Agent, settings: PersonalisationSettings, tool: ToolDescriptor | None) -> bool | None:
    if tool is None or not (filename := tool.login_files.get("ready")):
        return None
    try:
        return login_file_present(container_folder(home, agent, settings), filename)
    except (SecurityError, OSError):
        return None


def account_status(home: Path, settings: PersonalisationSettings | None, tools: list[ToolDescriptor]) -> tuple[list[AccountStatus], list[str]]:
    accounts: list[AccountStatus] = []
    missing_wiki: list[str] = []
    if settings is None:
        return accounts, missing_wiki
    descriptors = {tool.id: tool for tool in tools}
    platform = _tool_install.current_platform()
    pin = load_catalog(DEFAULT_SOURCE, "release").wiki if settings.knowledge_enabled and tools else None
    for agent in settings.agents:
        kind = placement(agent)
        tool = descriptors.get(agent.tool)
        name = tool.id if tool else "unknown"
        if kind == "ssh":
            accounts.append(AccountStatus(id=agent.id, tool=name, placement=kind, worker=ssh_alias(agent)))
        elif kind == "container":
            ready = _container_login_file(home, agent, settings, tool)
            accounts.append(AccountStatus(id=agent.id, tool=name, placement=kind, config_dir=agent.config_dir if tool else None, login_file_present=ready))
        elif tool is not None:
            config = _targets.account_folder(home, agent)
            version = _targets.installed_version(config, tool)
            if settings.knowledge_enabled and not _targets.is_default_folder(home, tool, config) and (pin is None or _targets.installed_version(config, tool, pin) is None):
                missing_wiki.append(agent.id)
            login = None
            if agent.provider is None and (filename := tool.login_files.get("ready")):
                login = login_file_present(config, filename)
                if login is False and platform not in tool.local_login_file_only_on:
                    login = None
            accounts.append(AccountStatus(id=agent.id, tool=name, config_dir=agent.config_dir, legion_version=version, local_login_file_present=login, can_lead=tool.can_lead(kind)))
        else:
            accounts.append(AccountStatus(id=agent.id, tool=name))
    return accounts, missing_wiki


def outlander_status(home: Path, tools: list[ToolDescriptor]) -> list[OutlanderStatus]:
    return [
        OutlanderStatus(tool=tool.id, config_dir=str(target[0]), legion_version=_targets.installed_version(target[0], tool)) for tool in tools if (target := _targets.outlander(home, tool)) is not None
    ]
