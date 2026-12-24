from functools import partial

from legion.core._settings_models import PersonalisationSettings, Worker
from legion.services.status._checks import Checks
from legion.services.status._models import (
    Fix,
    Issue,
    IssueCode,
    WorkerStatus,
)
from legion.services.workers._ssh import WorkerNeedsDeployError, require_system


def worker_status(settings: PersonalisationSettings, checks: Checks) -> list[WorkerStatus]:
    return [checks.read(f"Worker {worker.id}", partial(_read_worker, worker, checks)) or WorkerStatus(id=worker.id) for worker in settings.workers or []]


def _read_worker(worker: Worker, checks: Checks) -> WorkerStatus:
    try:
        system = require_system(worker.id, worker.os)
    except WorkerNeedsDeployError as error:
        checks.issues.append(Issue(code=IssueCode.WORKER_NEEDS_DEPLOY, item=worker.id, message=error.problem, fix=Fix(command=error.fix, needs_person=False)))
        system = None
    return WorkerStatus(id=worker.id, system=system)
