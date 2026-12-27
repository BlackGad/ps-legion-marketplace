from collections.abc import Callable
from pathlib import Path

from legion.core._generated import legion_hint
from legion.core._settings_models import placement
from legion.services.dispatch._contained import CommandTimeoutError
from legion.services.dispatch._container_base import BaseEngine, EngineNotRunningError
from legion.services.dispatch._security import SecurityError
from legion.services.guardians._guardian_store import missing_guardian_record
from legion.services.post.channels import offline_channels
from legion.services.status._accounts import account_status
from legion.services.status._checks import Checks
from legion.services.status._legion import command_checks, knowledge_status, legion_status
from legion.services.status._models import (
    ContainerStatus,
    Issue,
    IssueCode,
    ServiceReading,
    StatusReport,
)
from legion.services.status._settings import settings_status
from legion.services.status._workers import worker_status
from legion.services.stores import Stores


def install_issues(issues: list[Issue], command: str) -> list[Issue]:
    return [issue for issue in issues if issue.fix and not issue.fix.needs_person and issue.fix.command == f"{command} install"]


def waiting_repairs(home: Path, command: str) -> list[Issue]:
    checks = Checks(command)
    configuration = checks.read("Settings", lambda: settings_status(home, checks))
    command_checks(home, checks)
    if configuration and configuration.settings:
        checks.read("Knowledge", lambda: knowledge_status(home, configuration.settings, configuration.tools, checks))
    return install_issues(checks.issues, command)


def status(stores: Stores, read_service: Callable[[Path], ServiceReading], *, command: str | None = None, progress: Callable[[str], None] | None = None) -> StatusReport:
    home = stores.home
    checks = Checks(command or legion_hint(home))
    configuration = checks.read("Settings", lambda: settings_status(home, checks))
    settings = configuration.settings if configuration else None
    tools = configuration.tools if configuration else []
    guardians = checks.read("Guardians", stores.guardians.list_guardians)
    if guardians:
        for guardian, problem in guardians.problems.items():
            if problem == missing_guardian_record(guardian):
                checks.manual(IssueCode.GUARDIAN_NEEDS_DUTY, guardian, problem["problem"], problem["fix"])
            else:
                checks.manual(IssueCode.GUARDIAN_INVALID, "Guardians", problem["problem"], problem["fix"])

    reading = checks.read("Service", lambda: read_service(home))
    legion = legion_status(home, settings, tools, checks, reading, settings_known=configuration is not None and not configuration.problems)
    accounts = account_status(home, settings, tools, checks) if settings else []
    channels = reading.channels if reading and reading.service.state == "running" and reading.channels is not None else offline_channels(home)
    if reading and reading.service.state == "running" and reading.post_available and reading.channels is None:
        checks.failed("Channels", "The service could not read channel states")
    for channel in channels:
        if channel.fault:
            checks.manual(IssueCode.CHANNEL_CONNECTION, channel.id, channel.state, "Open Channels and choose this channel")
    containers = None
    if settings and any(placement(agent) == "container" for agent in settings.agents):
        if progress:
            progress("Checking the container engine...")
        try:
            BaseEngine(timeout=3)
        except SecurityError as error:
            containers = ContainerStatus(state="not running" if isinstance(error, EngineNotRunningError) else "not available")
            message = "The container engine did not answer in time" if isinstance(error, CommandTimeoutError) else str(error)
            checks.manual(IssueCode.CONTAINER_ENGINE_UNAVAILABLE, "Engine", message[:1].upper() + message[1:])
        else:
            containers = ContainerStatus(state="running")
    workers = worker_status(settings, legion.version, checks) if settings else []
    return StatusReport(
        legion=legion,
        accounts=accounts,
        channels=sorted(channels, key=lambda channel: not channel.fault),
        containers=containers,
        workers=workers,
        issues=checks.issues,
        show_setup=bool(configuration and not configuration.problems and configuration.descriptors_ready and guardians is not None and not guardians.guardians),
    )
