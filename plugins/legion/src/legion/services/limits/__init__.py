import time
from collections.abc import Sequence
from pathlib import Path
from typing import Optional

from pydantic import model_validator

from legion.core import _stop_event
from legion.core._home import legion_home, settings_path
from legion.core._settings_io import missing_settings_message
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.core._validate import read_text
from legion.services.limits._models import (
    CheckFailure,
    LimitRow,
    LimitSnapshot,
    limit_reached_line,
    reset_label,
)
from legion.services.limits._readings import (
    Reading,
    active_block,
    age_label,
    record_hit,
    render_reading,
    save_reading,
    saved_snapshot,
    snapshot,
)
from legion.services.limits.limit_probes import DEFAULT_TIMEOUT, LimitsError, account_rows
from legion.services.limits.limit_probes._ping import first_line

__all__ = ["AccountLimits", "active_block", "configured_accounts", "limit_reached_line", "limits", "record_hit", "report_lines", "save_reading", "snapshot"]


class AccountLimits(LimitSnapshot):
    account: str
    tool: str
    running: int

    @model_validator(mode="before")
    @classmethod
    def _legacy_receipt(cls, data: object) -> object:
        if isinstance(data, dict) and "state" not in data:
            return data | render_reading(Reading.model_validate(data)).model_dump()
        return data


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


def limits(home: Optional[Path], accounts: Sequence[str], timeout: float = DEFAULT_TIMEOUT, *, ping: bool = False) -> list[AccountLimits]:
    if isinstance(accounts, (str, bytes)):
        raise LimitsError("pass account ids as a list or tuple")
    if not accounts:
        raise LimitsError("name at least one account")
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
        if ping:
            reading = _ping_snapshot(home, agent, timeout)
        elif agent.provider:
            reading = LimitSnapshot(state="unknown", rows=[LimitRow(used="-", resets="-", status=f"pay per use, model {agent.provider.default}")])
        elif saved := saved_snapshot(home, agent):
            reading = saved
        elif agent.tool == "copilot":
            reading = LimitSnapshot(state="unknown", rows=[LimitRow(status="no readout")])
        else:
            reading = LimitSnapshot(state="unknown", rows=[LimitRow()])
        reports.append(AccountLimits(account=agent.id, tool=agent.tool, running=running[agent.tool, agent.id], **reading.model_dump()))
    return reports


def _ping_snapshot(home: Path, agent: Agent, timeout: float) -> LimitSnapshot:
    rows = account_rows(agent, home, timeout)
    if any(row.left.endswith("%") for row in rows) and save_reading(home, agent, rows, time.time()):
        return snapshot(home, agent)
    status = rows[0].status if rows else "no limit readout"
    if agent.provider and status == "token ok":
        return LimitSnapshot(state="unknown", rows=[LimitRow(used="-", resets="-", status=status)])
    reason: CheckFailure = "check failed"
    if status == "ping timed out":
        reason = "check timed out"
    elif status in ("no limit readout", "answers; no limit readout"):
        reason = "no limit readout"
    return snapshot(home, agent, reason=reason)


COLUMNS = ["Account", "Tool", "Running", "Window", "Left", "Resets at", "Status"]


def row_display(reading: LimitSnapshot, row: LimitRow) -> tuple[str, str, str]:
    left, resets, status = row.left, row.resets, row.status
    if reading.reset_at is not None:
        status = f"out until {reset_label(reading.reset_at)}"
    elif row.last_seen_left:
        left = f"unknown · last seen {row.last_seen_left} left, {age_label(reading.observed_at)}"
    elif left.endswith("%"):
        left = f"{left} left, {age_label(reading.observed_at)}"
    if reading.reason:
        status = reading.reason if status == "unknown" else f"{status} · {reading.reason}"
    return left, resets, status


def report_lines(reports: list[AccountLimits]) -> list[str]:
    rows = []
    for item in reports:
        for row in item.rows:
            rows.append([item.account, item.tool, str(item.running), row.window, *row_display(item, row)])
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
