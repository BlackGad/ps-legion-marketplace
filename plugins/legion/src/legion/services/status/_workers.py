import re
from functools import partial

from legion.core._settings_models import PersonalisationSettings, Worker
from legion.services.installation._update import compare_versions
from legion.services.status._checks import Checks
from legion.services.status._models import (
    IssueCode,
    WorkerStatus,
)
from legion.services.workers._ssh import WorkerNeedsDeployError, require_system


_RELEASE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")


def worker_status(settings: PersonalisationSettings, installed: str | None, checks: Checks) -> list[WorkerStatus]:
    return [checks.read(f"Worker {worker.id}", partial(_read_worker, worker, installed, checks)) or WorkerStatus(id=worker.id) for worker in settings.workers or []]


def _read_worker(worker: Worker, installed: str | None, checks: Checks) -> WorkerStatus:
    try:
        system = require_system(worker.id, worker.os)
    except WorkerNeedsDeployError as error:
        checks.repair(IssueCode.WORKER_NEEDS_DEPLOY, worker.id, error.problem, error.fix.removeprefix("legion "))
        system = None
    if system and _older_release(worker.version, installed):
        message = f"Worker {worker.id} has Legion {worker.version}. This computer has {installed}."
        checks.repair(IssueCode.WORKER_NEEDS_DEPLOY, worker.id, message, f"remote deploy {worker.id}")
    return WorkerStatus(id=worker.id, system=system, legion_version=worker.version)


def _older_release(worker: str | None, installed: str | None) -> bool:
    if not worker or not installed or not _RELEASE_VERSION.fullmatch(worker) or not _RELEASE_VERSION.fullmatch(installed):
        return False
    try:
        return compare_versions(worker, installed) < 0
    except ValueError:
        return False
