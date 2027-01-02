import os
import subprocess
import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import Literal, Optional

from pydantic import Field


from legion.core import _stop_event
from legion.core._home import (
    home_path,
    legion_home,
    resolve_directory,
    settings_path,
)
from legion.core._plugin import PackagedToolsError
from legion.core._settings_io import (
    SettingsError,
    load_or_empty,
    load_unchecked,
    missing_settings_message,
)
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    ResolvedWorker,
    UnknownWorkerError,
    placement,
    resolve_worker,
)
from legion.core._skill_limits import load_limits, tool_label
from legion.services.accounts._account_command import account_command
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import LauncherError, NewTerminalError
from legion.services.limits import _pool
from legion.services.limits._binding import matches_account_binding
from legion.services.limits._models import (
    CheckFailure,
    LimitRow,
    LimitSnapshot,
    limit_reached_line,
)
from legion.services.limits._backoff import (
    retry_deadline,
    save_retry_deadline,
)
from legion.services.limits.limit_probes import (
    PROBE_SECONDS,
    LimitsError,
    Measurement,
    ProbeError,
    ThrottledError,
    probe,
)
from legion.services.workers import _setup, _ssh

__all__ = [
    "AccountLimits",
    "LoginStatus",
    "check_account",
    "check_login",
    "configured_accounts",
    "login_refusal",
    "limit_reached_line",
    "limits",
]


AccountKind = Literal["local", "container", "remote"]


class AccountLimits(LimitSnapshot):
    account: str
    tool: str
    running: int
    pool: list[str] | None = None
    plan: str | None = None
    kinds: dict[str, AccountKind] = Field(default_factory=dict, exclude=True)


LoginStatus = Literal["pinned", "no pin", "signed out", "other identity", "failed"]


def login_refusal(agent: Agent, result: LoginStatus) -> str | None:
    if result == "pinned":
        return None
    account, tool = agent.id, tool_label(agent.tool)
    reason = {
        "no pin": f"account {account} has no verified {tool} sign-in",
        "signed out": f"account {account} is signed out of {tool}",
        "other identity": f"account {account} is signed in to {tool} as a different identity",
        "failed": f"could not verify {tool} sign-in for account {account}",
    }[result]
    return f"{reason}; run legion account signin {account}"


def check_login(
    home: Path,
    agent: Agent,
    worker: ResolvedWorker,
    login_probe: Callable[[float], tuple[str, ...] | None] | None,
    *,
    enroll: bool = False,
) -> LoginStatus:
    if login_probe is None:
        return "failed"
    deadline = time.monotonic() + PROBE_SECONDS
    try:
        identity = login_probe(deadline)
        if time.monotonic() >= deadline or (identity is not None and not (identity and all(part.strip() for part in identity))):
            return "failed"
        if enroll:
            if _pool.enroll_identity(home, agent, worker, identity):
                return "pinned"
            return "signed out" if identity is None else "failed"
        if not matches_account_binding(home, agent, worker.identity):
            return "failed"
        if identity is None:
            return "signed out"
        match = _pool.pinned_identity_matches(home, agent, worker, identity)
    except (LimitsError, PackagedToolsError, ProbeError, subprocess.TimeoutExpired, LauncherError, OSError, ValueError, SettingsError):
        return "failed"
    if match is None:
        return "no pin"
    return "pinned" if match else "other identity"


def _configured_settings(home: Optional[Path]) -> PersonalisationSettings:
    home = legion_home(home)
    file = settings_path(home)
    if not file.is_file():
        raise LimitsError(missing_settings_message(file))
    try:
        settings = load_unchecked(home)
    except SettingsError as error:
        raise LimitsError(str(error)) from None
    seen: set[str] = set()
    for agent in settings.agents:
        if agent.id in seen:
            raise LimitsError(f"duplicate account id '{agent.id}' in legion settings")
        seen.add(agent.id)
    return settings


def configured_accounts(home: Optional[Path]) -> list[Agent]:
    return _configured_settings(home).agents if os.path.lexists(settings_path(legion_home(home))) else []


def limits(
    home: Optional[Path],
    accounts: Sequence[str],
    *,
    progress: Callable[[str], None] | None = None,
    remote_probe: Callable[[ResolvedWorker, Agent, float], Measurement] | None = None,
) -> list[AccountLimits]:
    if isinstance(accounts, (str, bytes)):
        raise LimitsError("pass account ids as a list or tuple")
    if not accounts:
        raise LimitsError("name at least one account")
    home = legion_home(home)
    settings = _configured_settings(home)
    agents = {agent.id: agent for agent in settings.agents}
    # Validate the complete selection before contacting an account.
    selected = []
    for account in accounts:
        if not isinstance(account, str) or account not in agents:
            raise LimitsError(f"unknown account '{account}'")
        selected.append(agents[account])

    running = _stop_event.running_members(home)
    checked: dict[str, LimitSnapshot] = {}
    for agent in selected:
        if agent.id not in checked:
            if progress is not None:
                progress(agent.id)
            try:
                worker = resolve_worker(settings, agent.worker)
                if worker.alias is not None:
                    _ssh.require_system(worker.alias, worker.system)
            except UnknownWorkerError:
                checked[agent.id] = _unknown("worker unreachable")
            except _ssh.WorkerNeedsDeployError as error:
                # Keep the serialized row status used by CLI and MCP clients.
                checked[agent.id] = LimitSnapshot(
                    state="unknown",
                    rows=[LimitRow(status=f"worker {error.worker} was set up before deploy; run {error.fix} once.")],
                    reason="worker needs a deploy",
                    worker_deploy_message=str(error),
                )
            else:
                guest_probe = partial(remote_probe, worker, agent) if worker.identity is not None and remote_probe is not None else None
                checked[agent.id] = check_account(home, agent, guest_probe=guest_probe, worker_identity=worker.identity, worker=worker)
    # A worker alias or profile can change while a probe is running.
    subscriptions: dict[str, _pool.Subscription] = {}
    with suppress(LimitsError):
        subscriptions = _pool.subscriptions(home, _configured_settings(home))
    kinds: dict[str, AccountKind] = {}
    for agent in agents.values():
        place = placement(agent)
        kinds[agent.id] = "remote" if place == "ssh" else place
    return [_account_report(agent, checked[agent.id], running[agent.tool, agent.id], subscriptions.get(agent.id), kinds) for agent in selected]


def _foundry_snapshot() -> LimitSnapshot:
    return LimitSnapshot(state="unknown", rows=[LimitRow(used="-", status="pay per use · current deployment headroom unknown")])


def _local_provider_snapshot(observed_at: float) -> LimitSnapshot:
    return LimitSnapshot(state="unlimited", observed_at=observed_at, rows=[LimitRow(used="-", status="local · no limit")])


def _unknown(reason: CheckFailure) -> LimitSnapshot:
    return LimitSnapshot(state="unknown", rows=[LimitRow()], reason=reason)


def _preparation_failure(error: Exception) -> CheckFailure:
    if isinstance(error, NewTerminalError):
        return "open a new terminal"
    return "tool missing" if isinstance(error, LauncherError) and error.program_missing else "could not prepare the probe"


def _account_report(agent: Agent, reading: LimitSnapshot, running: int, subscription: _pool.Subscription | None, kinds: dict[str, AccountKind]) -> AccountLimits:
    if reading.state == "unlimited":
        subscription = None
    return AccountLimits(
        account=agent.id,
        tool=agent.tool,
        running=running,
        pool=subscription.pool if subscription else None,
        plan=subscription.plan if subscription else None,
        kinds={name: kinds[name] for name in (subscription.pool if subscription else [agent.id]) if name in kinds},
        worker_deploy_message=reading.worker_deploy_message,
        **reading.model_dump(),
    )


# Each check reports quota independently of the remembered subscription metadata.
def check_account(
    home: Path,
    agent: Agent,
    *,
    model: str | None = None,
    guest_probe: Callable[[float], Measurement] | None = None,
    guest_login: Callable[[float], tuple[str, ...] | None] | None = None,
    stop_requested: Callable[[], bool] | None = None,
    worker_identity: str | None = None,
    worker: ResolvedWorker | None = None,
) -> LimitSnapshot:
    if agent.provider:
        return _foundry_snapshot()
    try:
        worker = worker or resolve_worker(load_or_empty(home, references=False), agent.worker)
    except UnknownWorkerError:
        return _unknown("worker unreachable")
    destination = worker.kind
    local_provider = getattr(load_limits(agent.tool), "local_provider", None) if destination != "ssh" else None
    if local_provider:
        with suppress(OSError, RuntimeError):
            if local_provider(resolve_directory(home_path(agent.config_dir, home))):
                return _local_provider_snapshot(time.time())
    if destination != "local" and guest_probe is None:
        # Only the caller that holds the container or the pipe can probe.
        return _unknown("worker unreachable" if destination == "ssh" else "container check unavailable")
    if guest_probe is not None and not get_tool(agent.tool).presence_only:
        login = partial(_setup.probe_worker_login, worker, agent, stop_requested=stop_requested) if destination == "ssh" and worker_identity in (None, worker.identity) else guest_login
        status = check_login(home, agent, worker, login)
        if reason := login_refusal(agent, status):
            return LimitSnapshot(state="unknown", rows=[LimitRow(status=reason)], reason="sign-in verification failed")
    if retry_deadline(home, agent, worker=worker) is not None:
        return _unknown("check throttled")
    deadline = time.monotonic() + PROBE_SECONDS
    try:
        if guest_probe is not None:
            measurement = guest_probe(deadline)
        else:
            command = account_command(agent, home)
            # A sharing violation during cleanup must not replace the result of the probe.
            with tempfile.TemporaryDirectory(prefix="legion-limits-", ignore_cleanup_errors=True) as folder:
                measurement = probe(agent.tool, command, Path(folder), deadline)
        bound = worker_identity is None or matches_account_binding(home, agent, worker_identity)
    except ThrottledError as error:
        if error.retry_at is not None:
            save_retry_deadline(home, agent, error.retry_at, worker_identity=worker_identity)
        return _unknown(error.reason)
    except (ProbeError, subprocess.TimeoutExpired) as error:
        return _unknown(error.reason if isinstance(error, ProbeError) else "check timed out")
    except PackagedToolsError:
        raise
    except (KeyError, LauncherError, OSError, SettingsError, ValueError) as error:
        return _unknown(_preparation_failure(error))
    return _measured_snapshot(home, agent, worker, model, measurement) if bound else _unknown("account changed during the check")


def _measured_snapshot(home: Path, agent: Agent, worker: ResolvedWorker, model: str | None, measurement: Measurement) -> LimitSnapshot:
    if measurement.unlimited:
        return _local_provider_snapshot(measurement.observed_at)
    reset = max((reset for scope, reset in measurement.blocks.items() if scope is None or scope == model), default=None)
    if reset is not None and reset.timestamp() <= time.time():
        reset = None
    rows = measurement.rows or [LimitRow()]
    has_reading = any(row.window != "paid" and (row.used != "unknown" or row.reset_at is not None or row.status == "unlimited") for row in rows)
    if has_reading and measurement.identity is not None:
        _pool.remember(home, agent, worker, measurement.identity, plan=measurement.plan)
    return LimitSnapshot(state="current" if has_reading else "unknown", observed_at=measurement.observed_at, rows=rows, reset_at=reset)
