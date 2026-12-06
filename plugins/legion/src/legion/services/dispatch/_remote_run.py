# Host-side collection of a worker's sealed result, by the runner or the overseer.

import json
import re
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import IO, Self

from legion.core import _exchange_archive, _home, _settings_io
from legion.core._run import hidden_creation_flags
from legion.services import workers
from legion.services.accounts._account_command import valid_session_id
from legion.services.dispatch import _exchange, _journal
from legion.services.dispatch._admit import _require_lease, fingerprint, selected_account
from legion.services.dispatch._journal import DispatchError
from legion.services.limits import limit_reached_line, record_hit
from legion.services.repository import _lease
from legion.services.workers._setup import _refusal

_PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)


class CollectError(DispatchError):
    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


@dataclass(frozen=True)
class RemoteRun:
    worker: str
    identity: str
    token: str

    @classmethod
    def from_launch(cls, launch: Mapping[str, str]) -> Self:
        return cls(launch["worker"], launch["identity"], launch["run_token"])

    def _unreachable(self) -> CollectError:
        return CollectError(f"worker {self.worker} cannot be reached; try again later.", exit_code=4)

    def _call(self, verb: str, *, timeout: float = 30) -> bytes:
        try:
            reply = workers.run(self.worker, verb, _PROTOCOL, self.identity, self.token, timeout=timeout)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        if reply.failure:
            raise self._unreachable()
        if reply.code:
            raise CollectError(_refusal(self.worker, reply.out))
        return reply.out.rstrip(b"\r\n")

    def state(self) -> str:
        reply = self._call("state")
        if reply not in {b"absent", b"staged", b"finished", b"unknown"} and not re.fullmatch(rb"running [0-9]{1,32}", reply):
            raise CollectError(f"worker {self.worker}: invalid state reply.")
        return reply.decode("ascii")

    def result(self, archive: IO[bytes]) -> None:
        # Feed a potentially large bundle directly into the exchange's private archive file.
        try:
            call = workers.connect(self.worker, "result", _PROTOCOL, self.identity, self.token)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        print(f"Receiving result from worker {self.worker}...", file=sys.stderr, flush=True)
        try:
            reply = subprocess.run(
                call.command,
                stdin=subprocess.DEVNULL,
                stdout=archive,
                stderr=subprocess.PIPE,
                env=call.environment,
                timeout=900,
                creationflags=hidden_creation_flags(),
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise self._unreachable() from None
        if workers.classify(reply.returncode, reply.stderr):
            raise self._unreachable()
        if reply.returncode:
            archive.seek(0)
            raise CollectError(_refusal(self.worker, archive.read(512)))

    def stop(self) -> str:
        reply = self._call("stop", timeout=45)
        if reply not in {b"sealed", b"unknown"}:
            raise CollectError(f"worker {self.worker}: invalid stop reply.")
        return reply.decode("ascii")

    def discard(self) -> None:
        if self._call("discard") not in {b"discarded", b"skip: worker run (already done)", b"absent"}:
            raise CollectError(f"worker {self.worker}: invalid discard reply.")


@dataclass(frozen=True)
class _Outcome:
    exit_code: int | None
    stopped: bool
    session: str | None
    hit: bool
    reset_at: datetime | None
    observed_at: float

    @property
    def succeeded(self) -> bool:
        return self.exit_code == 0 and not self.stopped and not self.hit


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str):
        raise TypeError
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() is None:
        raise ValueError
    return instant


def _outcome(result: _exchange.Result) -> _Outcome:
    metadata = result.metadata
    if metadata is None or metadata.keys() != _exchange_archive.RESULT_KEYS:
        raise DispatchError("the worker result has invalid outcome fields")
    code, stopped, session, hit = (metadata[key] for key in ("exit", "stopped", "session", "hit"))
    if (code is not None and type(code) is not int) or type(stopped) is not bool or (session is not None and not isinstance(session, str)) or (hit is not None and not isinstance(hit, str)):
        raise DispatchError("the worker result has invalid outcome fields")
    try:
        observed = _timestamp(metadata["ended"]).timestamp()
        reset = _timestamp(hit) if hit is not None and hit != "unknown" else None
    except (OSError, OverflowError, TypeError, ValueError):
        raise DispatchError("the worker result has invalid outcome timestamps") from None
    return _Outcome(code, stopped, session if session and valid_session_id(session) else None, hit is not None, reset, observed)


def _save_quota(home: Path, id: str, account: str, launch: Mapping[str, object], outcome: _Outcome) -> None:
    try:
        agent = selected_account(home, account)
        if agent is not None and agent.worker is not None and fingerprint(home, agent) == launch["fingerprint"] and record_hit(home, agent, outcome.observed_at, outcome.reset_at):
            return
    except (_settings_io.SettingsError, StopIteration):
        pass
    print(f"legion: could not record the limit hit for dispatch {id}", file=sys.stderr, flush=True)


def _row(home: Path, id: str) -> _journal.Row:
    row = _journal.get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    return row


def collect_result(home: Path, id: str, *, runner_pid: int | None = None, stopped: bool = False) -> str:
    row = _row(home, id)
    launch = json.loads(row["launch"])
    remote = RemoteRun.from_launch(launch)
    account = json.loads(row["request"])["account"]
    outcome: _Outcome | None = None

    def should_import(result: _exchange.Result) -> bool:
        nonlocal outcome
        outcome = _outcome(result)
        return outcome.succeeded

    def record(_result: _exchange.Result) -> bool:
        assert outcome is not None
        quota = None
        if outcome.hit:
            quota = limit_reached_line(account, outcome.reset_at)
            _save_quota(home, id, account, launch, outcome)
        if runner_pid is None:
            return _journal.finish_late(home, id, row["state"], succeeded=outcome.succeeded, exit_code=outcome.exit_code, session_id=outcome.session, quota=quota)
        state = "stopped" if stopped or outcome.stopped else ("done" if outcome.succeeded else "failed")
        return _journal.finish(home, id, runner_pid, state, exit_code=outcome.exit_code, session_id=outcome.session, reason=quota, remote_cleanup=True)

    return _exchange.settle(home, id, receive=remote.result, should_import=should_import, record=record, discard=remote.discard)


def _abandon(home: Path, id: str, remote: RemoteRun) -> str:
    with _exchange.settlement_lock(home, id):
        row = _row(home, id)
        phase = json.loads(row["launch"]).get("remote")
        if phase is None:
            return f"skip: dispatch {id} (already collected)"
        if phase != "pending" or row["state"] not in ("lost", "stopped"):
            raise CollectError(f"dispatch {id} changed during collection; try again.")
        confirmed = False
        try:
            remote.stop()
            remote.discard()
            confirmed = True
        except CollectError:
            pass
        if not _journal.abandon_remote(home, id, confirmed=confirmed):
            raise DispatchError(f"dispatch {id} changed during collection")
    cleanup = "remote cleanup done" if confirmed else "remote cleanup not confirmed"
    return f"abandoned: dispatch {id}; {cleanup}"


def collect(home: Path, id: str, *, abandon: bool = False, codex_thread: str | None = None) -> str:
    row = _row(home, id)
    repo = _home.resolve_directory(Path(json.loads(row["request"])["repo"]))
    with _lease.guard(repo):
        _require_lease(repo, codex_thread, "collect")
        _journal.reconcile(home, recover_contained=False, dispatch_id=id)
        row = _row(home, id)
    launch = json.loads(row["launch"])
    phase = launch.get("remote")
    if "worker" not in launch:
        raise CollectError(f"dispatch {id} does not run on a remote worker.")
    if phase is None:
        return f"skip: dispatch {id} (already collected)"
    if phase == "cleanup":
        return collect_result(home, id)
    remote = RemoteRun.from_launch(launch)
    running = f"dispatch {id} is still running on worker {remote.worker}; try again later."
    if row["state"] in _journal.ACTIVE:
        raise CollectError(running, exit_code=5)
    if phase != "pending" or row["state"] not in ("lost", "stopped"):
        raise CollectError(f"dispatch {id} has an invalid remote phase or state.")
    if abandon:
        return _abandon(home, id, remote)
    state = remote.state()
    if state == "finished":
        return collect_result(home, id)
    if state.startswith("running "):
        raise CollectError(running, exit_code=5)
    raise CollectError(f"the outcome of dispatch {id} on worker {remote.worker} cannot be known; legion collect {id} --abandon gives it up.")
