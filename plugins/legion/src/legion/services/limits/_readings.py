import hashlib
import math
import os
import re
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, FiniteFloat

from legion.core import _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import home_path, owner_path_safe, resolve_directory
from legion.core._settings_models import Agent
from legion.services import workers
from legion.services.accounts._reading_files import reading_path
from legion.services.limits._models import (
    CheckFailure,
    LimitRow,
    LimitSnapshot,
    ResetTime,
    reset_label,
)

FRESH_SECONDS = 300


class Block(BaseModel):
    observed_at: FiniteFloat
    reset_at: ResetTime


class Reading(BaseModel):
    observed_at: FiniteFloat | None = None
    rows: list[LimitRow]
    binding: str | None = None
    # The latest observation is a limit hit whose reset is unknown.
    undated_hit: bool = False
    # The latest-ending dated block; it outlives newer readings until its reset.
    block: Block | None = None


def _safe_rows(rows: list[LimitRow]) -> list[LimitRow]:
    # Persist usage fields and known statuses; failure diagnostics may contain private data.
    saved = []
    for row in rows:
        window = row.window if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", row.window) else "-"
        used = row.used if row.left.endswith("%") else "unknown"
        resets = row.resets if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", row.resets) else "unknown"
        if row.reset_at is not None:
            resets = reset_label(row.reset_at)
        statuses = ("allowed", "allowed_warning", "rejected", "limit reached", "unlimited", "overage enabled", "entitlement unknown")
        status = row.status if row.status in statuses else "unknown"
        limit_id = row.limit_id if row.limit_id and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", row.limit_id) else None
        minutes = row.window_minutes if row.window_minutes and 0 < row.window_minutes < 10**9 else None
        if (used, resets, status) != ("unknown", "unknown", "unknown"):
            saved.append(LimitRow(window=window, used=used, resets=resets, status=status, reset_at=row.reset_at, limit_id=limit_id, window_role=row.window_role, window_minutes=minutes))
    return saved


def _binding(home: Path, agent: Agent) -> str:
    if agent.worker is not None:
        # A remote account's evidence belongs to the worker's identity, the account and its tool, so a repointed alias starts clean.
        return hashlib.sha256(f"{workers.binding(home, agent)}:{agent.tool}".encode()).hexdigest()
    folder = resolve_directory(home_path(agent.config_dir, home))
    bound = agent.model_copy(update={"config_dir": os.path.normcase(str(folder))})
    # A local account keeps the binding it had before workers existed, so saved readings stay valid.
    return hashlib.sha256(bound.model_dump_json(exclude={"id", "worker"}).encode()).hexdigest()


def _reading_file(home: Path, agent: Agent) -> Path:
    # A remote account's file is named by its binding, so another worker identity never reads or replaces it.
    return reading_path(home, _binding(home, agent) if agent.worker is not None else agent.id)


def _retry_path(home: Path, agent: Agent) -> Path:
    return _reading_file(home, agent).parent / "retry" / _binding(home, agent)


def retry_deadline(home: Path, agent: Agent) -> float | None:
    path = _retry_path(home, agent)
    if owner_path_safe(path, home):
        with suppress(OSError, ValueError):
            deadline = float(path.read_text(encoding="ascii"))
            if math.isfinite(deadline) and deadline > time.time():
                return deadline
    return None


def matches_account_binding(home: Path, agent: Agent, worker_identity: str | None) -> bool:
    settings = _settings_io.load_unchecked(home)
    return agent in settings.agents and (worker_identity is None or any(worker.id == agent.worker and worker.identity == worker_identity for worker in settings.workers or []))


def save_retry_deadline(home: Path, agent: Agent, deadline: float, *, worker_identity: str | None = None) -> None:
    with suppress(OSError, ValueError, _settings_io.SettingsError), _settings_io.writer(home):
        if not matches_account_binding(home, agent, worker_identity):
            return
        path = _retry_path(home, agent)
        if owner_path_safe(path, home) and deadline > (retry_deadline(home, agent) or time.time()):
            atomic_write_bytes(path, str(deadline).encode("ascii"), keep_mode=False)


def last_reading(home: Path, agent: Agent) -> Reading | None:
    path = _reading_file(home, agent)
    if not agent.provider and owner_path_safe(path, home):
        with suppress(OSError, ValueError):
            reading = Reading.model_validate_json(path.read_bytes())
            legacy = reading.binding is None and reading.block is None and agent.worker is None
            if reading.binding == _binding(home, agent) or legacy:
                return reading
    return None


def save_reading(home: Path, agent: Agent, rows: list[LimitRow], observed_at: float, *, blocked_until: datetime | None = None, worker_identity: str | None = None) -> bool:
    # The live reader supplies a block only after judging the original provider values.
    return _write_reading(home, agent, rows=_safe_rows(rows), observed_at=observed_at, reset_at=blocked_until, worker_identity=worker_identity)


def record_hit(home: Path, agent: Agent, observed_at: float, reset_at: datetime | None) -> bool:
    return _write_reading(home, agent, rows=[], observed_at=observed_at, reset_at=reset_at, hit=True)


def record_remote_hit(home: Path, account: str, admitted: list[str | None], observed_at: float, reset_at: datetime | None) -> bool:
    # An absent or changed account no longer owns this evidence.
    with suppress(OSError, ValueError, _settings_io.SettingsError), _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        agent = next((agent for agent in settings.agents if agent.id == account), None)
        if agent is None or agent.worker is None or [agent.tool, None, workers.binding(home, agent)] != admitted:
            return True
        return _save_locked(home, agent, rows=[], observed_at=observed_at, reset_at=reset_at, hit=True)
    return False


def _write_reading(home: Path, agent: Agent, *, rows: list[LimitRow], observed_at: float, reset_at: datetime | None, hit: bool = False, worker_identity: str | None = None) -> bool:
    with suppress(OSError, ValueError, _settings_io.SettingsError), _settings_io.writer(home):
        # A run can finish after its account was renamed, removed or replaced.
        if matches_account_binding(home, agent, worker_identity):
            return _save_locked(home, agent, rows=rows, observed_at=observed_at, reset_at=reset_at, hit=hit)
    return False


def _save_locked(home: Path, agent: Agent, *, rows: list[LimitRow], observed_at: float, reset_at: datetime | None, hit: bool) -> bool:
    path = _reading_file(home, agent)
    if not owner_path_safe(path, home) or agent.provider or not math.isfinite(observed_at) or not (rows or hit):
        return False
    block = None
    if reset_at is not None:
        with suppress(ValueError, OSError, OverflowError):
            candidate = Block(observed_at=observed_at, reset_at=reset_at)
            if candidate.reset_at.timestamp() > observed_at:
                block = candidate
    previous = last_reading(home, agent) or Reading(rows=[])
    latest = previous.observed_at
    undated_hit = hit and block is None
    if latest is None or latest < observed_at or (latest == observed_at and hit):
        latest = observed_at
    elif block is None:
        # A hit is always saved; an older reading is saved only if it repeats the latest one.
        return hit or (latest == observed_at and previous.rows == rows)
    else:
        rows, undated_hit = previous.rows, previous.undated_hit
    # A reading taken before a block's reset cannot describe capacity after it, so the block stays until a later one.
    kept = previous.block if previous.block and previous.block.reset_at.timestamp() > min(time.time(), latest) else None
    if kept and (block is None or (block.reset_at, block.observed_at) < (kept.reset_at, kept.observed_at)):
        block = kept
    reading = Reading(observed_at=latest, rows=rows, binding=_binding(home, agent), undated_hit=undated_hit, block=block)
    if reading != previous:
        atomic_write_bytes(path, reading.model_dump_json(exclude_none=True).encode(), keep_mode=False)
    return True


def _active_block(reading: Reading, now: float) -> Block | None:
    return reading.block if reading.block and now < reading.block.reset_at.timestamp() else None


def active_block(home: Path, agent: Agent, *, now: float | None = None) -> datetime | None:
    reading = last_reading(home, agent)
    block = _active_block(reading, time.time() if now is None else now) if reading else None
    return block.reset_at if block else None


def render_reading(reading: Reading, *, reason: CheckFailure | None = None, now: float | None = None) -> LimitSnapshot:
    now = time.time() if now is None else now
    if block := _active_block(reading, now):
        return LimitSnapshot(state="current", observed_at=block.observed_at, rows=[LimitRow()], reset_at=block.reset_at, reason=reason)
    observed_at = reading.observed_at
    historical = reason is not None or observed_at is None or not 0 <= now - observed_at < FRESH_SECONDS or (reading.block is not None and observed_at < reading.block.reset_at.timestamp())
    rows = []
    for row in _safe_rows(reading.rows):
        if historical or (row.reset_at is not None and row.reset_at.timestamp() <= now):
            last_seen = row.left if row.left.endswith("%") else None
            rows.append(LimitRow(window=row.window, reset_at=row.reset_at, last_seen_left=last_seen, limit_id=row.limit_id, window_role=row.window_role, window_minutes=row.window_minutes))
        else:
            rows.append(row)
    if any(row.left.endswith("%") for row in rows):
        state = "current"
    elif any(row.last_seen_left for row in rows):
        state = "historical"
    else:
        state = "unknown"
    if not rows:
        rows = [LimitRow(status="limit reached, resets unknown" if reading.undated_hit else "unknown")]
    return LimitSnapshot(state=state, observed_at=observed_at, rows=rows, reason=reason)


def saved_snapshot(home: Path, agent: Agent, *, reason: CheckFailure | None = None, now: float | None = None) -> LimitSnapshot | None:
    reading = last_reading(home, agent)
    return render_reading(reading, reason=reason, now=now) if reading else None


def snapshot(home: Path, agent: Agent, *, reason: CheckFailure | None = None, now: float | None = None) -> LimitSnapshot:
    return saved_snapshot(home, agent, reason=reason, now=now) or LimitSnapshot(state="unknown", rows=[LimitRow()], reason=reason)


def age_label(observed_at: float | None) -> str:
    if observed_at is None or (age := time.time() - observed_at) < 0:
        return "age unavailable"
    minutes = int(age // 60)
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 1440:
        return f"{minutes // 60} h ago"
    return f"{minutes // 1440} d ago"
