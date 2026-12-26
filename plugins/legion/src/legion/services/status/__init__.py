from collections.abc import Callable
from pathlib import Path

from legion.core._generated import legion_hint
from legion.core._home import settings_path
from legion.core._settings_models import placement
from legion.services.dispatch._container_base import BaseEngine
from legion.services.dispatch._security import SecurityError
from legion.services.post.channels import offline_channels
from legion.services.status._accounts import account_status
from legion.services.status._checks import Checks
from legion.services.status._legion import legion_status
from legion.services.status._models import ContainerStatus, IssueCode, ServiceReading, StatusReport
from legion.services.status._settings import settings_status
from legion.services.status._workers import worker_status
from legion.services.stores import Stores


def status(stores: Stores, read_service: Callable[[Path], ServiceReading], *, command: str | None = None) -> StatusReport:
    home = stores.home
    checks = Checks(command or legion_hint(home))
    configuration = checks.read("Settings", lambda: settings_status(home))
    settings = configuration.settings if configuration else None
    tools = configuration.tools if configuration else []
    if configuration:
        for problem in configuration.problems:
            checks.manual(IssueCode.SETTINGS_INVALID, "Settings", problem["problem"], f"{problem['fix'].rstrip('.')}. File: {settings_path(home)}")
        if not configuration.descriptors_ready:
            checks.manual(IssueCode.DESCRIPTORS_INVALID, "Descriptors", "Legion's bundled descriptors could not be read", "Check the Legion installation")

    guardians = checks.read("Guardians", stores.guardians.list_guardians)
    if guardians:
        for problem in guardians.problems.values():
            checks.manual(IssueCode.GUARDIAN_INVALID, "Guardians", problem["problem"], problem["fix"])

    reading = checks.read("Service", lambda: read_service(home))
    legion = legion_status(home, settings, tools, checks, reading, settings_known=configuration is not None and not configuration.problems)
    accounts = account_status(home, settings, tools, checks) if settings else []
    channels = reading.channels if reading and reading.service.state == "running" and reading.channels is not None else offline_channels(home)
    for channel in channels:
        if channel.fault:
            checks.manual(IssueCode.CHANNEL_CONNECTION, channel.id, channel.state, "Open Channels and choose this channel")
    containers = None
    if settings and any(placement(agent) == "container" for agent in settings.agents):
        try:
            BaseEngine(timeout=5)
        except SecurityError as error:
            containers = ContainerStatus(state="not running")
            checks.manual(IssueCode.CONTAINER_ENGINE_UNAVAILABLE, "Engine", f"{str(error)[:1].upper()}{str(error)[1:]}", "Start the container engine and check that this login can access it")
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
