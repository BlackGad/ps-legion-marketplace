# Codex prints no limits; its session file in the account folder holds the last rate_limits it saw.

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

from pydantic import (
    AwareDatetime,
    BaseModel,
    FiniteFloat,
    ValidationError,
)

from legion.core._home import owner_path_safe
from legion.core._run import RunResult
from legion.services.accounts._account_command import AccountCommand, reported_session_id
from legion.services.limits._models import LimitRow
from legion.services.limits.limit_probes._ping import (
    format_reset_time,
    format_used_percent,
    ping,
    ping_failure,
)

ARGUMENTS = ["exec", "ping"]
RETRY = re.compile(r"try again at (.+?)\.?\s*$", re.IGNORECASE)


class Window(BaseModel):
    used_percent: Optional[FiniteFloat] = None
    window_minutes: Optional[int] = None
    resets_at: Optional[FiniteFloat] = None


class RateLimits(BaseModel):
    primary: Optional[Window] = None
    secondary: Optional[Window] = None


class RateLimitsPayload(BaseModel):
    rate_limits: Optional[RateLimits] = None


# Newer sessions put rate_limits in the payload, older ones at the top.
class RateLimitsRecord(BaseModel):
    timestamp: Optional[AwareDatetime] = None
    payload: Optional[RateLimitsPayload] = None
    rate_limits: Optional[RateLimits] = None


class SessionPayload(BaseModel):
    id: Optional[str] = None


class SessionMeta(BaseModel):
    type: Optional[str] = None
    payload: Optional[SessionPayload] = None


# Codex needs a git folder to run.
def read(command: AccountCommand, folder: Path, timeout: float) -> list[LimitRow]:
    started = datetime.now(UTC)
    return rows(ping(command, ARGUMENTS, timeout, git=True), folder, started)


def rows(result: RunResult, folder: Path, started: datetime) -> list[LimitRow]:
    if result.timed_out:
        return [LimitRow(status="ping timed out")]
    # A quota error names the time to try again.
    text = result.error + "\n" + result.output
    quota = next((line for line in text.splitlines() if re.search("hit your usage limit", line, re.IGNORECASE)), None)
    if quota is not None:
        retry = RETRY.search(quota)
        return [LimitRow(resets=retry.group(1) if retry else "unknown", status="limit reached")]
    if result.exit_code != 0:
        return [LimitRow(status=ping_failure(result, "usage limit"))]
    session_id = reported_session_id(result.error) or reported_session_id(result.output)
    if session_id and (reading := member_reading(folder, session_id, started)):
        return reading[0]
    return [LimitRow(status="no limit readout")]


def _window_rows(limits: RateLimits) -> list[LimitRow]:
    found = []
    for name, window in (("primary", limits.primary), ("secondary", limits.secondary)):
        if window is None:
            continue
        used = format_used_percent(window.used_percent) if window.used_percent is not None else "unknown"
        resets = format_reset_time(window.resets_at) if window.resets_at else "unknown"
        found.append(LimitRow(window=window_name(window.window_minutes, name), used=used, resets=resets))
    return found


# The window name from its length in minutes: 300 is 5h, 10080 is 7d.
def window_name(minutes: Optional[int], fallback: str) -> str:
    if not minutes:
        return fallback
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def member_reading(folder: Path, session_id: str, started: datetime) -> tuple[list[LimitRow], float] | None:
    sessions = folder / "sessions"
    latest: tuple[list[LimitRow], float] | None = None
    for file in sessions.rglob(f"rollout-*-{session_id}*.jsonl"):
        if not file.stem.endswith(f"-{session_id}") and f"-{session_id}_" not in file.stem:
            continue
        try:
            if not owner_path_safe(file, folder) or not file.is_file():
                continue
            with file.open(encoding="utf-8") as lines:
                metadata = SessionMeta.model_validate_json(lines.readline())
                if metadata.type != "session_meta" or not metadata.payload or metadata.payload.id != session_id:
                    continue
                limits, observed = _latest_limits(lines, started)
            if limits is not None and observed is not None and (latest is None or latest[1] < observed.timestamp()):
                latest = _window_rows(limits), observed.timestamp()
        except (OSError, ValueError):
            continue
    return latest


def _latest_limits(lines: Iterable[str], since: datetime) -> tuple[RateLimits | None, datetime | None]:
    limits = None
    observed = None
    for line in lines:
        if '"rate_limits"' not in line:
            continue
        try:
            record = RateLimitsRecord.model_validate_json(line)
        except ValidationError:
            continue
        if record.timestamp is None or record.timestamp < since:
            continue
        found = (record.payload and record.payload.rate_limits) or record.rate_limits
        if found and (found.primary or found.secondary):
            limits, observed = found, record.timestamp
    return limits, observed
