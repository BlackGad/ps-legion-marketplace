from collections.abc import Callable
from functools import partial
from importlib.metadata import version
from pathlib import Path

from pydantic import BaseModel

from legion.core._plugin import DEFAULT_SOURCE
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor, placement
from legion.services.installation import _knowledge_hub, _uv_tool
from legion.services.lifecycle import _targets
from legion.services.lifecycle._catalog import load_catalog
from legion.services.status._checks import Checks
from legion.services.status._models import (
    Fix,
    Issue,
    IssueCode,
    KnowledgeStatus,
    LegionStatus,
    ServiceReading,
    ServiceStatus,
)


class HostStatus(BaseModel):
    service: ServiceStatus
    post: str


def legion_status(
    home: Path, settings: PersonalisationSettings | None, tools: list[ToolDescriptor], checks: Checks, read_service: Callable[[Path], ServiceReading], *, settings_known: bool
) -> LegionStatus:
    installed = checks.read("Version", lambda: _version(home, checks))
    service = checks.read("Service", partial(read_service, home))
    host = _host_status(service, checks) if service else None
    knowledge = checks.read("Knowledge", lambda: _knowledge(home, settings, tools, checks)) if settings_known else None
    return LegionStatus(
        version=installed,
        service=host.service if host else ServiceStatus(),
        post=host.post if host else "Unknown",
        knowledge=knowledge or KnowledgeStatus(state="unknown"),
        folder=str(home / ".legion"),
    )


def _version(home: Path, checks: Checks) -> str:
    if failure := _uv_tool.handover_failure(home):
        checks.manual(IssueCode.HANDOVER_FAILED, "Version", failure, "Check the replacement log before retrying")
    return version("legion")


def _host_status(reading: ServiceReading, checks: Checks) -> HostStatus:
    service = reading.service
    if service.state == "running":
        if not reading.post_available:
            checks.issues.append(Issue(code=IssueCode.POST_UNAVAILABLE, item="Post", message="The service reports that Post is unavailable"))
        return HostStatus(service=service, post="Ready" if reading.post_available else "Unavailable")
    if service.state == "unknown":
        checks.issues.append(Issue(code=IssueCode.CHECK_FAILED, item="Service", message=reading.message))
        return HostStatus(service=service, post="Unknown")
    checks.issues.append(Issue(code=IssueCode.SERVICE_STOPPED, item="Service", message=reading.message, fix=Fix(command="legion service register", needs_person=False)))
    return HostStatus(service=service, post="Waiting for the service")


def _knowledge(home: Path, settings: PersonalisationSettings | None, tools: list[ToolDescriptor], checks: Checks) -> KnowledgeStatus:
    enabled = settings.knowledge_enabled if settings else None
    if not enabled:
        return KnowledgeStatus(state="off" if enabled is False else "not asked")
    hub = _knowledge_hub.hub_status(home)
    if hub == "invalid":
        checks.manual(IssueCode.KNOWLEDGE_UNAVAILABLE, "Knowledge", "The knowledge hub is invalid", "Check the knowledge hub folder and its configuration")
    elif hub == "missing":
        checks.issues.append(Issue(code=IssueCode.KNOWLEDGE_UNAVAILABLE, item="Knowledge", message="The knowledge hub is missing", fix=Fix(command="legion install", needs_person=False)))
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
        checks.issues.append(
            Issue(
                code=IssueCode.KNOWLEDGE_UNAVAILABLE,
                item="Knowledge",
                message=f"The knowledge plugin is missing for {', '.join(missing)}",
                fix=Fix(command="legion install", needs_person=False),
            )
        )
    return KnowledgeStatus(state="on", hub=hub, hub_repository=_knowledge_hub.is_repository(home), missing_accounts=missing)
