from importlib.metadata import version
from pathlib import Path

from legion.core._plugin import DEFAULT_SOURCE
from legion.core._service_contract import MANUAL_RESTART
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor, placement
from legion.services.installation import _knowledge_hub, _uv_tool
from legion.services.installation._update import installed_service_outdated
from legion.services.lifecycle import _targets
from legion.services.lifecycle._catalog import load_catalog
from legion.services.status._checks import Checks
from legion.services.status._models import (
    Issue,
    IssueCode,
    KnowledgeStatus,
    LegionStatus,
    ServiceReading,
    ServiceStatus,
)


def legion_status(home: Path, settings: PersonalisationSettings | None, tools: list[ToolDescriptor], checks: Checks, reading: ServiceReading | None, *, settings_known: bool) -> LegionStatus:
    installed = checks.read("Version", lambda: _version(home, checks))
    if checks.read("Command", _uv_tool.command_path_missing):
        checks.repair(IssueCode.COMMAND_NOT_ON_PATH, "Command", "New terminals cannot find the Legion command.", "install")
    service = reading.service if reading else ServiceStatus()
    post = "Unknown"
    if reading and service.state == "running":
        if reading.port_warning:
            checks.issues.append(Issue(code=IssueCode.SERVICE_PORT_UNAVAILABLE, item="Port", message=reading.port_warning))
        if installed_service_outdated(service.version, installed):
            message = f"{outdated_service(installed, service.version)}."
            if reading.login_start_available:
                checks.repair(IssueCode.SERVICE_OUTDATED, "Service", message, "service register", needs_person=True)
            else:
                checks.manual(IssueCode.SERVICE_OUTDATED, "Service", message, MANUAL_RESTART)
        post = "Ready" if reading.post_available else "Unavailable"
        if not reading.post_available:
            checks.issues.append(Issue(code=IssueCode.POST_UNAVAILABLE, item="Post", message=reading.post_error or "The service reports that Post is unavailable"))
    elif reading and service.state == "unknown":
        checks.issues.append(Issue(code=IssueCode.CHECK_FAILED, item="Service", message=reading.message))
    elif reading and service.state == "stopped":
        checks.repair(IssueCode.SERVICE_STOPPED, "Service", reading.message, "service register")
        post = "Waiting for the service"
    knowledge = checks.read("Knowledge", lambda: _knowledge(home, settings, tools, checks)) if settings_known else None
    return LegionStatus(
        version=installed,
        service=service,
        post=post,
        knowledge=knowledge or KnowledgeStatus(state="unknown"),
        folder=str(home / ".legion"),
    )


def outdated_service(installed: str | None, running: str | None) -> str:
    return f"Legion {installed} is installed, but the service is still running {running}"


def _version(home: Path, checks: Checks) -> str:
    failure = _uv_tool.handover_failure(home)
    if failure:
        if failure.kind == "uninstall":
            checks.manual(IssueCode.REMOVAL_FAILED, "Version", "Legion could not finish uninstalling")
        elif failure.message:
            checks.manual(IssueCode.HANDOVER_FAILED, "Version", failure.message)
        else:
            checks.repair(IssueCode.HANDOVER_FAILED, "Version", "Legion could not finish updating.", "install")
    return version("legion")


def _knowledge(home: Path, settings: PersonalisationSettings | None, tools: list[ToolDescriptor], checks: Checks) -> KnowledgeStatus:
    enabled = settings.knowledge_enabled if settings else None
    if not enabled:
        return KnowledgeStatus(state="off" if enabled is False else "not asked")
    hub = _knowledge_hub.hub_status(home)
    if hub != "ready":
        if _knowledge_hub.can_prepare_hub(home):
            message = "The knowledge hub is missing." if hub == "missing" else "The knowledge hub is incomplete or damaged."
            checks.repair(IssueCode.KNOWLEDGE_UNAVAILABLE, "Knowledge", message, "install")
        else:
            checks.manual(IssueCode.KNOWLEDGE_UNAVAILABLE, "Knowledge", "Legion cannot safely repair the knowledge hub", "Check that the hub and its files are accessible without links")
    descriptors = {tool.id: tool for tool in tools}
    missing = []
    if settings and tools:
        pin = load_catalog(DEFAULT_SOURCE, "release").wiki
        for agent in settings.agents:
            if placement(agent) == "local" and (tool := descriptors.get(agent.tool)) is not None:
                folder = _targets.account_folder(home, agent)
                if not _targets.is_default_folder(home, tool, folder) and (pin is None or _targets.installed_version(folder, tool, pin) is None):
                    missing.append(agent.id)
    if missing:
        checks.repair(IssueCode.KNOWLEDGE_UNAVAILABLE, "Knowledge", f"The knowledge plugin is missing for {', '.join(missing)}", "install")
    return KnowledgeStatus(state="on", hub=hub, hub_repository=_knowledge_hub.is_repository(home), missing_accounts=missing)
