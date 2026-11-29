import re
import time
from contextlib import suppress
from pathlib import Path

from filelock import FileLock
from pydantic import BaseModel, FiniteFloat

from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe
from legion.core._settings_models import Agent
from legion.services.limits.limit_probes._ping import LimitRow


class Reading(BaseModel):
    observed_at: FiniteFloat
    rows: list[LimitRow]


def _path(home: Path, agent: Agent) -> Path:
    return home / ".legion" / "temp" / "limits" / f"{agent.id}.json"


def _safe_rows(rows: list[LimitRow]) -> list[LimitRow]:
    # Persist usage fields and known statuses; failure diagnostics may contain private data.
    saved = []
    for row in rows:
        used = row.used if re.fullmatch(r"-?\d{1,9}%", row.used) else "unknown"
        resets = row.resets if re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", row.resets) else "unknown"
        status = row.status if row.status in ("allowed", "allowed_warning", "rejected", "limit reached") else "unknown"
        if (used, resets, status) != ("unknown", "unknown", "unknown"):
            saved.append(LimitRow(window=row.window, used=used, resets=resets, status=status))
    return saved


def last_reading(home: Path, agent: Agent) -> Reading | None:
    path = _path(home, agent)
    if owner_path_safe(path, home):
        with suppress(OSError, ValueError):
            return Reading.model_validate_json(path.read_bytes())
    return None


def save_reading(home: Path, agent: Agent, rows: list[LimitRow], observed_at: float) -> bool:
    path = _path(home, agent)
    lock = path.with_suffix(".lock")
    if agent.provider or not (rows := _safe_rows(rows)) or not owner_path_safe(path, home) or not owner_path_safe(lock, home):
        return False
    # Concurrent members can finish out of order. Keep the most recent observation.
    with suppress(OSError), FileLock(lock, timeout=1):
        previous = last_reading(home, agent)
        if previous is None or previous.observed_at <= observed_at:
            reading = Reading(observed_at=observed_at, rows=rows)
            atomic_write_bytes(path, reading.model_dump_json().encode(), keep_mode=False)
            return True
    return False


def age_label(observed_at: float) -> str:
    minutes = max(0, int((time.time() - observed_at) // 60))
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 1440:
        return f"{minutes // 60} h ago"
    return f"{minutes // 1440} d ago"
