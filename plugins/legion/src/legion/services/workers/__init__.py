# SSH worker transport and identity bindings.

from pathlib import Path

from legion.core import _settings_io
from legion.core._settings_models import Agent, ssh_alias
from legion.services.workers._ssh import (
    Call,
    Failure,
    Reply,
    WorkerError,
    check_config,
    classify,
    connect,
    run,
)

__all__ = ["Call", "Failure", "Reply", "WorkerError", "binding", "check_config", "classify", "connect", "run", "worker_identity"]

# A read-only account lookup before the worker has an enrolled identity.
UNENROLLED = "0" * 32


def worker_identity(home: Path, agent: Agent) -> str:
    # Settings validation guarantees that a remote account names an enrolled worker.
    alias = ssh_alias(agent)
    if alias is None:
        raise WorkerError(f"account {agent.id} does not run on an SSH worker")
    settings = _settings_io.load_unchecked(home)
    return next(worker.identity for worker in settings.workers or [] if worker.id == alias)


def binding(home: Path, agent: Agent) -> str:
    # What fingerprints, resume and limits evidence bind to, together with the tool: the machine's identity and the account.
    return f"worker:{worker_identity(home, agent)}:{agent.id}"
