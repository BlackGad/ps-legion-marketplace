# Host-side collection of a worker's sealed result, by the runner or the overseer.

import json
import re
import subprocess
import sys
import tarfile
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Event, Timer
from typing import IO, Self

from legion.core import _exchange_archive, _home
from legion.core._run import hidden_creation_flags
from legion.services import workers
from legion.services.accounts._account_command import valid_session_id
from legion.services.dispatch import _exchange, _journal
from legion.services.dispatch._admit import _require_lease
from legion.services.dispatch._journal import DispatchError
from legion.services.limits import limit_reached_line, record_remote_hit
from legion.services.repository import _lease
from legion.services.workers._setup import _refusal

_PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)
# One header and at most one padding block per named member, then the end marker and record padding.
_RESULT_WIRE_LIMIT = sum(_exchange_archive.RESULT_LIMITS.values()) + tarfile.BLOCKSIZE * (2 * len(_exchange_archive.RESULT_LIMITS) + 2) + tarfile.RECORDSIZE


def _ssh_diagnostic(stderr: IO[bytes]) -> bytes:
    prefix = stderr.read(4096)
    while stderr.read(65536):
        pass
    return prefix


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
            code, diagnostic = self._receive(call, archive)
        except (OSError, subprocess.TimeoutExpired):
            raise self._unreachable() from None
        if workers.classify(code, diagnostic):
            raise self._unreachable()
        if code:
            archive.seek(0)
            raise CollectError(_refusal(self.worker, archive.read(512)))

    def _receive(self, call: workers.Call, archive: IO[bytes]) -> tuple[int, bytes]:
        with (
            subprocess.Popen(
                call.command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=call.environment,
                creationflags=hidden_creation_flags(),
            ) as process,
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            assert process.stdout is not None
            assert process.stderr is not None
            timed_out = Event()

            def kill() -> None:
                with suppress(OSError):
                    process.kill()

            def expire() -> None:
                timed_out.set()
                kill()

            timer = Timer(900, expire)
            timer.start()
            try:
                diagnostic = executor.submit(_ssh_diagnostic, process.stderr)
                remaining = _RESULT_WIRE_LIMIT
                while chunk := process.stdout.read(min(remaining + 1, 65536)):
                    if len(chunk) > remaining:
                        raise CollectError(f"worker {self.worker}: result archive exceeds the transfer limit")
                    archive.write(chunk)
                    remaining -= len(chunk)
                code = process.wait()
                stderr = diagnostic.result()
                if timed_out.is_set():
                    raise self._unreachable()
                return code, stderr
            finally:
                timer.cancel()
                kill()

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
    # SQLite INTEGER is signed 64-bit. A stop can occur before the member produces an exit code.
    if code is not None and (type(code) is not int or not -(2**63) <= code < 2**63):
        raise DispatchError("the worker result has invalid outcome fields")
    if type(stopped) is not bool or (code is None and not stopped) or (session is not None and not isinstance(session, str)) or (hit is not None and not isinstance(hit, str)):
        raise DispatchError("the worker result has invalid outcome fields")
    try:
        observed = _timestamp(metadata["ended"]).timestamp()
        reset = _timestamp(hit) if hit is not None and hit != "unknown" else None
    except (OSError, OverflowError, TypeError, ValueError):
        raise DispatchError("the worker result has invalid outcome timestamps") from None
    return _Outcome(code, stopped, session if session and valid_session_id(session) else None, hit is not None, reset, observed)


def _row(home: Path, id: str) -> _journal.Row:
    row = _journal.get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    return row


def _settle(home: Path, id: str, directory: Path, row: _journal.Row, *, runner_pid: int | None = None, stopped: bool = False) -> str:
    launch = json.loads(row["launch"])
    remote = RemoteRun.from_launch(launch)
    account = json.loads(row["request"])["account"]
    outcome: _Outcome | None = None

    def should_import(result: _exchange.Result) -> bool:
        nonlocal outcome
        outcome = _outcome(result)
        if outcome.hit and not record_remote_hit(home, account, launch["fingerprint"], outcome.observed_at, outcome.reset_at):
            raise CollectError(f"could not record the limit hit for dispatch {id}; collection is still pending")
        return outcome.succeeded

    def record(_result: _exchange.Result) -> bool:
        assert outcome is not None
        quota = limit_reached_line(account, outcome.reset_at) if outcome.hit else None
        if runner_pid is None:
            return _journal.finish_late(home, id, row["state"], succeeded=outcome.succeeded, exit_code=outcome.exit_code, session_id=outcome.session, quota=quota)
        state = "stopped" if stopped or outcome.stopped else ("done" if outcome.succeeded else "failed")
        return _journal.finish(home, id, runner_pid, state, exit_code=outcome.exit_code, session_id=outcome.session, reason=quota, remote_cleanup=True, remote_collected=True)

    return _exchange.settle(home, id, directory, row, receive=remote.result, should_import=should_import, record=record, discard=remote.discard)


def _repo(row: _journal.Row) -> Path:
    return _home.resolve_directory(Path(json.loads(row["request"])["repo"]))


def collect_result(home: Path, id: str, *, runner_pid: int, stopped: bool = False) -> str:
    with _exchange.settlement_lock(home, id) as directory, _lease.guard(_repo(_row(home, id)), timeout=30):
        row = _row(home, id)
        phase = json.loads(row["launch"]).get("remote")
        if row["runner_pid"] != runner_pid or (row["state"] != "running" and phase not in (None, "cleanup")):
            raise DispatchError(f"dispatch {id} changed during collection")
        return _settle(home, id, directory, row, runner_pid=runner_pid, stopped=stopped)


def _abandon(home: Path, id: str, remote: RemoteRun, *, retry: bool, can_discard: bool) -> str:
    if not retry and not _journal.abandon_remote(home, id):
        raise DispatchError(f"dispatch {id} changed during abandonment")

    unconfirmed = f"abandoned: dispatch {id}; remote cleanup not confirmed"
    if not can_discard:
        if not retry and not _journal.finish_abandon(home, id, confirmed=False):
            raise DispatchError(f"dispatch {id} changed during abandonment")
        return unconfirmed
    try:
        remote.discard()
    except CollectError:
        return unconfirmed
    if not _journal.finish_abandon(home, id, confirmed=True):
        raise DispatchError(f"dispatch {id} changed during abandonment")
    return f"abandoned: dispatch {id}; remote cleanup done"


def collect(home: Path, id: str, *, abandon: bool = False, codex_thread: str | None = None) -> str:
    with _exchange.settlement_lock(home, id) as directory:
        repo = _repo(_row(home, id))
        with _lease.guard(repo):
            _require_lease(repo, codex_thread, "collect")
            _journal.reconcile(home, recover_contained=False, dispatch_id=id)
            row = _row(home, id)
        launch = json.loads(row["launch"])
        phase = launch.get("remote")
        if "worker" not in launch:
            raise CollectError(f"dispatch {id} does not run on a remote worker.")
        remote = RemoteRun.from_launch(launch)
        running = f"dispatch {id} is still running on worker {remote.worker}; try again later."
        if row["state"] in _journal.ACTIVE:
            raise CollectError(running, exit_code=5)
        if phase is None:
            return _exchange.settlement_status(id, row)
        if phase in ("pending", "abandon") and row["state"] not in ("lost", "stopped"):
            raise CollectError(f"dispatch {id} has an invalid remote phase or state.")
        if phase == "pending" and not abandon:
            state = remote.state()
            if state.startswith("running "):
                raise CollectError(running, exit_code=5)
            if state != "finished":
                raise CollectError(f"the outcome of dispatch {id} on worker {remote.worker} cannot be known; legion collect {id} --abandon gives it up.")

        with _lease.guard(repo):
            _require_lease(repo, codex_thread, "collect")
            if phase == "abandon" or (phase == "pending" and abandon):
                try:
                    stopped = remote.stop()
                except CollectError:
                    stopped = None
                if stopped == "sealed":
                    if not abandon:
                        return _settle(home, id, directory, row)
                    raise CollectError(f"dispatch {id} has a result ready; run legion collect {id}")
                return _abandon(home, id, remote, retry=phase == "abandon", can_discard=stopped is not None)
            return _settle(home, id, directory, row)
