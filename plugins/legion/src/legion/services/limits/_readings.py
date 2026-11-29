import re
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from pydantic import BaseModel, FiniteFloat

from legion.core import _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import owner_path_safe, same_path
from legion.core._settings_models import Agent
from legion.services.limits.limit_probes._ping import LimitRow


class Reading(BaseModel):
    observed_at: FiniteFloat
    rows: list[LimitRow]


def _path(home: Path, account: str) -> Path:
    return home / ".legion" / "temp" / "limits" / f"{account}.json"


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
    path = _path(home, agent.id)
    if owner_path_safe(path, home):
        with suppress(OSError, ValueError):
            return Reading.model_validate_json(path.read_bytes())
    return None


def save_reading(home: Path, agent: Agent, rows: list[LimitRow], observed_at: float) -> bool:
    path = _path(home, agent.id)
    if agent.provider or not (rows := _safe_rows(rows)) or not owner_path_safe(path, home):
        return False
    with suppress(OSError, _settings_io.SettingsError), _settings_io.writer(home):
        # A run can finish after its account was renamed, removed or replaced.
        if agent not in _settings_io.load_unchecked(home).agents:
            return False
        # Concurrent members can finish out of order. Keep the most recent observation.
        previous = last_reading(home, agent)
        if previous is None or previous.observed_at <= observed_at:
            reading = Reading(observed_at=observed_at, rows=rows)
            atomic_write_bytes(path, reading.model_dump_json().encode(), keep_mode=False)
            return True
    return False


# Move or remove a reading while the caller holds the settings lock.
@contextmanager
def change_account_reading(home: Path, account: str, new_id: str | None = None) -> Iterator[None]:
    source = _path(home, account)
    target = _path(home, new_id) if new_id is not None else None
    if not owner_path_safe(source, home) or (target is not None and not owner_path_safe(target, home)):
        raise OSError("the account's limits cache path is unsafe")
    if target is not None and same_path(source, target):
        yield
        return

    saved = source.read_bytes() if source.exists() else None
    if target is not None:
        if saved is None:
            target.unlink(missing_ok=True)
        else:
            atomic_write_bytes(target, saved, keep_mode=False)
    try:
        source.unlink(missing_ok=True)
        yield
    except BaseException:
        if saved is not None:
            atomic_write_bytes(source, saved, keep_mode=False)
        if target is not None:
            target.unlink(missing_ok=True)
        raise


def age_label(observed_at: float) -> str:
    minutes = max(0, int((time.time() - observed_at) // 60))
    if minutes < 1:
        return "just now"
    if minutes < 60:
        return f"{minutes} min ago"
    if minutes < 1440:
        return f"{minutes // 60} h ago"
    return f"{minutes // 1440} d ago"
