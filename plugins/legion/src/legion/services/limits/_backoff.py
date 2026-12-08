# A server's explicit retry time for a quota check is the only limits state Legion keeps; it constrains the next check, never reports capacity.

import hashlib
import math
import os
import time
from contextlib import suppress
from pathlib import Path

from legion.core import _settings_io
from legion.core._atomic_write import atomic_write_bytes
from legion.core._home import home_path, owner_path_safe, resolve_directory
from legion.core._settings_models import Agent, ResolvedWorker, resolve_worker
from legion.services import workers


def _binding(home: Path, agent: Agent, worker: ResolvedWorker) -> str:
    if worker.identity is not None:
        # A remote account's backoff belongs to the worker's identity, the account and its tool, so a repointed alias starts clean.
        return hashlib.sha256(f"{worker.alias}:{workers.binding(worker.identity, agent)}:{agent.tool}".encode()).hexdigest()
    folder = resolve_directory(home_path(agent.config_dir, home))
    bound = agent.model_copy(update={"config_dir": os.path.normcase(str(folder))})
    profile = bound.model_dump_json(exclude={"id", "worker"})
    return hashlib.sha256(f"{worker.kind}:{profile}".encode()).hexdigest()


def _retry_path(home: Path, agent: Agent, worker: ResolvedWorker | None = None) -> Path:
    if worker is None:
        worker = resolve_worker(_settings_io.load_or_empty(home, references=False), agent.worker)
    return home / ".legion" / "temp" / "limits" / "retry" / _binding(home, agent, worker)


def retry_deadline(home: Path, agent: Agent, *, worker: ResolvedWorker | None = None) -> float | None:
    path = _retry_path(home, agent, worker)
    if owner_path_safe(path, home):
        with suppress(OSError, ValueError):
            deadline = float(path.read_text(encoding="ascii"))
            if math.isfinite(deadline) and deadline > time.time():
                return deadline
    return None


def matches_account_binding(home: Path, agent: Agent, worker_identity: str | None) -> bool:
    settings = _settings_io.load_unchecked(home)
    return agent in settings.agents and (worker_identity is None or resolve_worker(settings, agent.worker).identity == worker_identity)


def save_retry_deadline(home: Path, agent: Agent, deadline: float, *, worker_identity: str | None = None) -> None:
    with suppress(OSError, ValueError, _settings_io.SettingsError), _settings_io.writer(home):
        if not matches_account_binding(home, agent, worker_identity):
            return
        path = _retry_path(home, agent)
        if owner_path_safe(path, home) and deadline > (retry_deadline(home, agent) or time.time()):
            atomic_write_bytes(path, str(deadline).encode("ascii"), keep_mode=False)
