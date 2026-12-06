import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Optional

from pydantic import model_validator

from legion.core import _stop_event
from legion.core._home import legion_home, settings_path
from legion.core._settings_io import SettingsError, missing_settings_message
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.core._validate import read_text
from legion.services import workers
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launchers import LauncherError
from legion.services.limits._models import (
    CheckFailure,
    LimitRow,
    LimitSnapshot,
    limit_reached_line,
    reset_label,
)
from legion.services.limits._readings import (
    Block,
    Reading,
    active_block,
    age_label,
    matches_account_binding,
    record_hit,
    record_remote_hit,
    render_reading,
    save_reading,
    retry_deadline,
    save_retry_deadline,
    snapshot,
)
from legion.services.limits.limit_probes import (
    PROBE_SECONDS,
    LimitsError,
    Measurement,
    ProbeError,
    ThrottledError,
    probe,
)

__all__ = [
    "AccountLimits",
    "active_block",
    "account_snapshot",
    "check_account",
    "configured_accounts",
    "limit_reached_line",
    "limits",
    "record_hit",
    "record_remote_hit",
    "report_lines",
    "save_reading",
    "snapshot",
]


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
        raise LimitsError("legion settings are not valid: " + str(error).splitlines()[0]) from None
    seen: set[str] = set()
    for agent in agents:
        if agent.id in seen:
            raise LimitsError(f"duplicate account id '{agent.id}' in legion settings")
        seen.add(agent.id)
    return agents


def limits(
    home: Optional[Path],
    accounts: Sequence[str],
    *,
    progress: Callable[[str], None] | None = None,
    remote_probe: Callable[[str, Agent, float], Measurement] | None = None,
) -> list[AccountLimits]:
    if isinstance(accounts, (str, bytes)):
        raise LimitsError("pass account ids as a list or tuple")
    if not accounts:
        raise LimitsError("name at least one account")
    home = legion_home(home)
    agents = {agent.id: agent for agent in configured_accounts(home)}
    # Validate the complete selection before contacting an account.
    selected = []
    for account in accounts:
        if not isinstance(account, str) or account not in agents:
            raise LimitsError(f"unknown account '{account}'")
        selected.append(agents[account])

    running = _stop_event.running_members(home)
    reports = []
    checked: dict[str, LimitSnapshot] = {}
    for agent in selected:
        if agent.id not in checked:
            if progress is not None:
                progress(agent.id)
            if agent.worker and remote_probe is not None:
                try:
                    identity = workers.worker_identity(home, agent)
                    checked[agent.id] = check_account(home, agent, guest_probe=partial(remote_probe, identity, agent), worker_identity=identity)
                except (SettingsError, StopIteration):
                    checked[agent.id] = LimitSnapshot(state="unknown", rows=[LimitRow()], reason="worker unreachable")
            else:
                checked[agent.id] = check_account(home, agent)
        reading = checked[agent.id]
        reports.append(AccountLimits(account=agent.id, tool=agent.tool, running=running[agent.tool, agent.id], **reading.model_dump()))
    return reports


def _foundry_snapshot() -> LimitSnapshot:
    return LimitSnapshot(state="unknown", rows=[LimitRow(used="-", resets="-", status="pay per use · current deployment headroom unknown")])


def account_snapshot(home: Path, agent: Agent, *, reason: CheckFailure | None = None) -> AccountLimits:
    reading = _foundry_snapshot() if agent.provider else snapshot(home, agent, reason=reason)
    running = _stop_event.running_members(home)[agent.tool, agent.id]
    return AccountLimits(account=agent.id, tool=agent.tool, running=running, **reading.model_dump())


def check_account(
    home: Path,
    agent: Agent,
    *,
    guest_probe: Callable[[float], Measurement] | None = None,
    unavailable: CheckFailure | None = None,
    worker_identity: str | None = None,
) -> LimitSnapshot:
    if agent.provider:
        return _foundry_snapshot()
    if (agent.guest or agent.worker) and guest_probe is None:
        # Only the caller that holds the container or the pipe can probe; without it, saved evidence and the caller's reason.
        return snapshot(home, agent, reason=unavailable or ("worker unreachable" if agent.worker else "guest check unavailable"))
    if retry_deadline(home, agent) is not None:
        return snapshot(home, agent, reason="check throttled")
    deadline = time.monotonic() + PROBE_SECONDS
    try:
        if guest_probe is not None:
            reading = guest_probe(deadline)
        else:
            command = account_command(agent, home)
            with tempfile.TemporaryDirectory(prefix="legion-limits-") as folder:
                reading = probe(agent.tool, command, Path(folder), deadline)
        if time.monotonic() >= deadline:
            return snapshot(home, agent, reason="check timed out")
    except ThrottledError as error:
        if error.retry_at is not None:
            save_retry_deadline(home, agent, error.retry_at, worker_identity=worker_identity)
        return snapshot(home, agent, reason=error.reason)
    except ProbeError as error:
        return snapshot(home, agent, reason=error.reason)
    except subprocess.TimeoutExpired:
        return snapshot(home, agent, reason="check timed out")
    except (KeyError, LauncherError, OSError, ValueError):
        return snapshot(home, agent, reason="check failed")
    if save_reading(home, agent, reading.rows, reading.observed_at, blocked_until=reading.blocked_until, worker_identity=worker_identity):
        return snapshot(home, agent)
    saved = snapshot(home, agent, reason="no limit readout")
    reset = reading.blocked_until
    if reset is not None and reset.timestamp() > time.time() and (saved.reset_at is None or reset > saved.reset_at):
        with suppress(OSError, ValueError, SettingsError):
            if worker_identity is None or matches_account_binding(home, agent, worker_identity):
                block = Block(observed_at=reading.observed_at, reset_at=reset)
                return render_reading(Reading(rows=[], block=block), reason=saved.reason)
    return saved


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
        status = f"{status} · {reading.reason}"
    return left, resets, status


def report_lines(reports: list[AccountLimits]) -> list[str]:
    rows = []
    for item in reports:
        for row in item.rows:
            window = f"{row.limit_id}/{row.window}" if row.limit_id else row.window
            rows.append([item.account, item.tool, str(item.running), window, *row_display(item, row)])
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
