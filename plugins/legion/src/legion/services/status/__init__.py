from collections.abc import Callable
from pathlib import Path

from legion.core._generated import legion_hint
from legion.core._home import settings_path
from legion.services.status._accounts import account_status
from legion.services.status._checks import Checks
from legion.services.status._legion import legion_status
from legion.services.status._models import IssueCode, ServiceReading, StatusReport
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

    legion = legion_status(home, settings, tools, checks, read_service, settings_known=configuration is not None and not configuration.problems)
    accounts = account_status(home, settings, tools, checks) if settings else []
    workers = worker_status(settings, legion.version, checks) if settings else []
    return StatusReport(
        legion=legion,
        accounts=accounts,
        workers=workers,
        issues=checks.issues,
        show_setup=bool(configuration and not configuration.problems and configuration.descriptors_ready and guardians is not None and not guardians.guardians),
    )
