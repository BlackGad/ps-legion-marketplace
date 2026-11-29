import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Optional

from pydantic import BaseModel, ConfigDict

from legion.core import _stop_event
from legion.core._home import legion_home, settings_path
from legion.core._settings_io import missing_settings_message
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.core._validate import read_text
from legion.services.limits._readings import age_label, last_reading, save_reading
from legion.services.limits.limit_probes import DEFAULT_TIMEOUT, LimitsError, account_rows
from legion.services.limits.limit_probes._ping import LimitRow, first_line


class AccountLimits(BaseModel):
    model_config = ConfigDict(frozen=True)

    account: str
    tool: str
    running: int
    observed_at: float | None = None
    rows: list[LimitRow]


def configured_accounts(home: Optional[Path]) -> list[Agent]:
    home = legion_home(home)
    file = settings_path(home)
    if not file.is_file():
        raise LimitsError(missing_settings_message(file))
    try:
        agents = PersonalisationSettings.model_validate_json(read_text(file)).agents
    except (OSError, ValueError) as error:
        raise LimitsError("legion settings are not valid: " + first_line(str(error))) from None
    seen: set[str] = set()
    for agent in agents:
        if agent.id in seen:
            raise LimitsError(f"duplicate account id '{agent.id}' in legion settings")
        seen.add(agent.id)
    return agents


def limits(home: Optional[Path], accounts: Sequence[str], timeout: float = DEFAULT_TIMEOUT, *, ping: Callable[[Agent], None] | None = None) -> list[AccountLimits]:
    if isinstance(accounts, (str, bytes)):
        raise LimitsError("pass account ids as a list or tuple")
    if not accounts:
        raise LimitsError("name at least one account")
    if ping is not None and len(accounts) != 1:
        raise LimitsError("--ping requires exactly one --id")
    home = legion_home(home)
    agents = {agent.id: agent for agent in configured_accounts(home)}
    # Validate the complete selection before starting any potentially billable probe.
    selected = []
    for account in accounts:
        if account not in agents:
            raise LimitsError(f"unknown account '{account}'")
        selected.append(agents[account])

    running = _stop_event.running_members(home)
    reports = []
    for agent in selected:
        observed_at = None
        if ping is not None:
            ping(agent)
            rows = account_rows(agent, home, timeout)
            now = time.time()
            if save_reading(home, agent, rows, now):
                observed_at = now
        elif agent.provider:
            rows = [LimitRow(used="-", resets="-", status=f"pay per use, model {agent.provider.default}")]
        elif agent.tool == "copilot":
            rows = [LimitRow(status="no readout")]
        elif reading := last_reading(home, agent):
            rows, observed_at = reading.rows, reading.observed_at
        else:
            rows = [LimitRow()]
        reports.append(AccountLimits(account=agent.id, tool=agent.tool, running=running[agent.tool, agent.id], rows=rows, observed_at=observed_at))
    return reports


COLUMNS = ["Account", "Tool", "Running", "Window", "Left", "Resets at", "Status"]


def report_lines(reports: list[AccountLimits]) -> list[str]:
    rows = []
    for item in reports:
        age = age_label(item.observed_at) if item.observed_at is not None else None
        for row in item.rows:
            left = row.left
            if age:
                left = f"{left}{' left' if left.endswith('%') else ''}, {age}"
            rows.append([item.account, item.tool, str(item.running), row.window, left, row.resets, row.status])
    if not rows:
        return ["No accounts yet; run legion add."]
    return table_lines(rows)


# As PowerShell's Format-Table -AutoSize: a blank line, the header, dashes, then the rows;
# columns as wide as their longest text, one space apart, the last one not padded.
def table_lines(rows: list[list[str]]) -> list[str]:
    table = [COLUMNS, ["-" * len(name) for name in COLUMNS], *rows]
    widths = [max(len(row[column]) for row in table) for column in range(len(COLUMNS))]
    lines = [""]
    for row in table:
        cells = [cell.ljust(width) for cell, width in zip(row, widths, strict=True)]
        lines.append(" ".join([*cells[:-1], row[-1]]))
    return lines
