from pathlib import Path

from legion.console import (
    Cell,
    ListPiece,
    Section,
    View,
)
from legion.core._output import no_accounts
from legion.core._settings_io import DAMAGE_HINT
from legion.reports._name_cells import account_cell, account_tools
from legion.reports._report import Reading, report_errors
from legion.services.status._accounts import account_status
from legion.services.status._checks import Checks
from legion.services.status._models import AccountStatus, IssueCode
from legion.services.status import _settings


class AccountsReport:
    def __init__(self, home: Path, command: str) -> None:
        self.home = home
        self.command = command

    def read(self) -> Reading[list[AccountStatus]]:
        checks = Checks(self.command)
        with report_errors(OSError, ValueError):
            configuration = _settings.settings_status(self.home, checks)
        if any(issue.message == DAMAGE_HINT for issue in checks.issues):
            return Reading([], note=DAMAGE_HINT)
        rows = account_status(self.home, configuration.settings, configuration.tools, checks) if configuration.settings else []
        count = len(configuration.problems) + int(not configuration.descriptors_ready)
        count += sum(issue.code == IssueCode.CHECK_FAILED for issue in checks.issues)
        note = f"{count} {'problem' if count == 1 else 'problems'} found. Run legion status to see them." if count else ""
        return Reading(rows, note=note)

    def view(self, reading: Reading[list[AccountStatus]]) -> View:
        accounts = reading.data
        if not accounts:
            return View([] if reading.note else [ListPiece([], [], no_accounts(self.command))])
        tools = account_tools(agent.tool for agent in accounts)
        headers = ["Account", "Tool", "Placement", "Details"]
        rows = []
        for agent in accounts:
            if agent.placement == "ssh":
                detail = f"worker {agent.worker}"
            elif agent.placement == "container":
                detail = {True: "login file present", False: "sign-in needed", None: "login checked at run"}[agent.login_file_present]
            else:
                detail = f"legion {agent.legion_version or 'missing'}"
            row = [
                account_cell(agent.id, agent.tool, tools.get(agent.tool), tool_in_columns=True),
                Cell(agent.tool, role="muted"),
                Cell(agent.placement),
                Cell(detail),
            ]
            rows.append(row)
        return View([Section("Accounts"), ListPiece(headers, rows)])
