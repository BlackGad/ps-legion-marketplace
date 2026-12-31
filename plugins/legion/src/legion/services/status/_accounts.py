from contextlib import suppress
from functools import partial
from importlib.metadata import version
from pathlib import Path

from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ToolDescriptor,
    placement,
    ssh_alias,
)
from legion.services.dispatch._security import SecurityError, container_folder, login_file_present
from legion.services.installation import _tool_install
from legion.services.lifecycle._targets import account_folder, installed_version
from legion.services.status._checks import Checks
from legion.services.status._models import AccountStatus, IssueCode


def account_status(home: Path, settings: PersonalisationSettings, tools: list[ToolDescriptor], checks: Checks) -> list[AccountStatus]:
    descriptors = {tool.id: tool for tool in tools}
    versions = {worker.id: worker.version for worker in settings.workers or []}
    accounts = []
    for agent in settings.agents:
        kind = placement(agent)
        worker = ssh_alias(agent) if kind == "ssh" else None
        fallback = AccountStatus(id=agent.id, tool=agent.tool, placement=kind, worker=worker, legion_version=versions.get(worker) if worker else None)
        account = checks.read(f"Account {agent.id}", partial(_read_account, home, settings, agent, descriptors.get(agent.tool), fallback)) or fallback
        if account.login_file_present is False:
            checks.repair(IssueCode.ACCOUNT_SIGNED_OUT, agent.id, f"{agent.id} is signed out", f"account signin {agent.id}", needs_person=True)
        accounts.append(account)
    return accounts


def _read_account(home: Path, settings: PersonalisationSettings, agent: Agent, tool: ToolDescriptor | None, row: AccountStatus) -> AccountStatus:
    if row.placement == "ssh" or tool is None:
        return row
    filename = tool.login_files.get("ready")
    if row.placement == "container":
        login = None
        if filename:
            with suppress(SecurityError):
                login = login_file_present(container_folder(home, agent, settings), filename)
        return row.model_copy(update={"config_dir": agent.config_dir, "login_file_present": login})
    if tool.plugin is None:
        return row.model_copy(update={"legion_version": version("legion"), "config_dir": agent.config_dir if tool.config_env else None})
    folder = account_folder(home, agent)
    login = login_file_present(folder, filename) if filename and agent.provider is None else None
    if login is False and _tool_install.current_platform() not in tool.local_login_file_only_on:
        login = None
    return row.model_copy(update={"config_dir": agent.config_dir, "legion_version": installed_version(folder, tool), "login_file_present": login, "can_lead": tool.can_lead("local")})
