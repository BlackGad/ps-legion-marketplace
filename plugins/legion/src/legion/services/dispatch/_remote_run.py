# Host-side SSH exchange for a worker run.

import json
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from io import BytesIO
from pathlib import Path
from threading import Event, Timer
from typing import (
    IO,
    Literal,
    NotRequired,
    Self,
    TypedDict,
)

from legion.core import _exchange_archive, _home
from legion.core._run import hidden_creation_flags
from legion.core._settings_models import Agent
from legion.services import workers
from legion.services.accounts._account_command import valid_session_id
from legion.services.dispatch import (
    _attachments,
    _contained_git,
    _exchange,
    _journal,
)
from legion.services.dispatch._admit import _require_lease
from legion.services.dispatch._journal import DispatchError
from legion.services.limits import limit_reached_line, record_remote_hit
from legion.services.limits.limit_probes import Measurement, ProbeError, probe_stdio
from legion.services.repository import _lease
from legion.services.workers._setup import _refusal

_PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)
SILENCE_SECONDS = 15 * 60
# One header and at most one padding block per named member, then the end marker and record padding.
_RESULT_WIRE_LIMIT = sum(_exchange_archive.RESULT_LIMITS.values()) + tarfile.BLOCKSIZE * (2 * len(_exchange_archive.RESULT_LIMITS) + 2) + tarfile.RECORDSIZE
# Each invalid source byte can become a three-byte replacement character.
_PROGRESS_TEXT_LIMIT = 3 * _exchange_archive.PROGRESS_BYTES
_PROGRESS_WIRE_LIMIT = _PROGRESS_TEXT_LIMIT + len(b"skipped 18446744073709551615 bytes\n")


def silence_deadline(reply: str | None, last_counter: int, deadline: float, now: float) -> tuple[Literal["finished", "waiting", "lost"], int, float]:
    if reply == "finished":
        return "finished", last_counter, deadline
    if reply and reply.startswith("running "):
        counter = int(reply.removeprefix("running "))
        if counter > last_counter:
            return "waiting", counter, now + SILENCE_SECONDS
    return ("lost" if now >= deadline else "waiting"), last_counter, deadline


def _ssh_diagnostic(stderr: IO[bytes]) -> bytes:
    prefix = stderr.read(4096)
    while stderr.read(65536):
        pass
    return prefix


class CollectError(DispatchError):
    def __init__(self, message: str, exit_code: int = 1) -> None:
        super().__init__(message)
        self.exit_code = exit_code


class RemoteLaunch(TypedDict):
    worker: str
    identity: str
    run_token: str
    launch_id: str
    args: list[str]
    stdin: Literal["brief", "none"]
    commit: str
    ref: str | None
    fingerprint: list[str | None]
    attachment_directory: NotRequired[str]


@dataclass(frozen=True)
class RemoteRun:
    worker: str
    identity: str
    token: str

    @classmethod
    def from_launch(cls, launch: RemoteLaunch) -> Self:
        return cls(launch["worker"], launch["identity"], launch["run_token"])

    def _unreachable(self) -> CollectError:
        return CollectError(f"worker {self.worker} cannot be reached; try again later.", exit_code=4)

    def _call(self, verb: str, *operands: str, timeout: float = 30, deadline: float | None = None) -> bytes:
        try:
            reply = workers.run(self.worker, verb, _PROTOCOL, self.identity, self.token, *operands, timeout=timeout, deadline=deadline)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        if reply.failure:
            raise self._unreachable()
        if reply.code:
            raise CollectError(_refusal(self.worker, reply.out))
        return reply.out

    def probe(self, agent: Agent, cwd: Path, deadline: float) -> Measurement:
        try:
            call = workers.connect(self.worker, "probe", _PROTOCOL, self.identity, agent.id, deadline=deadline)
        except workers.WorkerError:
            raise ProbeError("worker unreachable") from None
        return probe_stdio(agent.tool, call.command, call.environment, cwd, deadline, wait_for_exit=True)

    def stage(self, home: Path, request: Mapping[str, str], launch: RemoteLaunch) -> None:
        root = _home.run_folder(home)
        if not _home.owner_path_safe(root, home):
            raise DispatchError(_home.link_refusal(root))
        target = _contained_git.Target(Path(request["worktree"]), launch["commit"], launch["ref"])
        brief = Path(request["brief"])
        if not _home.owner_path_safe(brief, target.worktree):
            raise DispatchError(_home.link_refusal(brief))
        try:
            call = workers.connect(self.worker, "stage", _PROTOCOL, self.identity, self.token, target.commit)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        with tempfile.TemporaryDirectory(dir=root, prefix="remote-") as scratch:
            spec = Path(scratch) / "launch.json"
            spec.write_text(json.dumps({"args": launch["args"], "stdin": launch["stdin"] == "brief", "mode": request["mode"]}), encoding="utf-8")
            objects = Path(scratch) / _exchange_archive.INPUT_PACK
            _exchange.pack_objects(target, objects)
            inbox = _attachments.inbox_path(home, launch.get("attachment_directory"))
            with tempfile.TemporaryFile(dir=scratch) as archive:
                _exchange.pack(home, archive, brief, objects, inbox=inbox, launch=spec)
                _exchange.send_archive(home, launch["launch_id"], call.command, archive, environment=call.environment, label=f"inputs to worker {self.worker}")

    def start(self, account: str) -> None:
        self._call("start", account)

    def state(self, *, deadline: float | None = None) -> str:
        reply = self._call("state", deadline=deadline).rstrip(b"\r\n")
        if reply not in {b"absent", b"staged", b"finished", b"unknown"} and not re.fullmatch(rb"running [0-9]{1,32}", reply):
            raise CollectError(f"worker {self.worker}: invalid state reply.")
        return reply.decode("ascii")

    def result(self, archive: IO[bytes]) -> None:
        self._download("result", archive, limit=_RESULT_WIRE_LIMIT, timeout=900, label="result archive")

    def _download(self, verb: str, destination: IO[bytes], *, limit: int, timeout: float, label: str) -> None:
        try:
            call = workers.connect(self.worker, verb, _PROTOCOL, self.identity, self.token)
        except workers.WorkerError as error:
            raise CollectError(str(error)) from None
        if verb == "result":
            print(f"Receiving result from worker {self.worker}...", file=sys.stderr, flush=True)
        try:
            code, diagnostic = self._receive(call, destination, limit=limit, timeout=timeout, label=label)
        except (OSError, subprocess.TimeoutExpired):
            raise self._unreachable() from None
        if workers.classify(code, diagnostic):
            raise self._unreachable()
        if code:
            destination.seek(0)
            raise CollectError(_refusal(self.worker, destination.read(512)))

    def _receive(self, call: workers.Call, destination: IO[bytes], *, limit: int, timeout: float, label: str) -> tuple[int, bytes]:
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

            timer = Timer(timeout, expire)
            timer.start()
            try:
                diagnostic = executor.submit(_ssh_diagnostic, process.stderr)
                remaining = limit
                while chunk := process.stdout.read(min(remaining + 1, 65536)):
                    if len(chunk) > remaining:
                        raise CollectError(f"worker {self.worker}: {label} exceeds the transfer limit")
                    destination.write(chunk)
                    remaining -= len(chunk)
                code = process.wait()
                stderr = diagnostic.result()
                if timed_out.is_set():
                    raise self._unreachable()
                return code, stderr
            finally:
                timer.cancel()
                kill()
                process.stdout.close()

    def stop(self) -> str:
        reply = self._call("stop", timeout=45).rstrip(b"\r\n")
        if reply not in {b"sealed", b"unknown"}:
            raise CollectError(f"worker {self.worker}: invalid stop reply.")
        return reply.decode("ascii")

    def discard(self) -> None:
        if self._call("discard").rstrip(b"\r\n") not in {b"discarded", b"skip: worker run (already done)", b"absent"}:
            raise CollectError(f"worker {self.worker}: invalid discard reply.")

    def progress(self) -> str:
        reply = BytesIO()
        self._download("progress", reply, limit=_PROGRESS_WIRE_LIMIT, timeout=30, label="progress reply")
        data = reply.getvalue()
        header, newline, body = data.partition(b"\n")
        if not newline or not re.fullmatch(rb"skipped [0-9]{1,20} bytes", header) or len(body) > _PROGRESS_TEXT_LIMIT:
            raise CollectError(f"worker {self.worker}: invalid progress reply.")
        return data.decode("utf-8", errors="replace")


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


def progress(home: Path, id: str) -> str:
    launch = json.loads(_row(home, id)["launch"])
    if "worker" not in launch:
        raise CollectError(f"dispatch {id} does not run on a remote worker.")
    if launch.get("remote") is None:
        raise CollectError(f"dispatch {id} has no remote progress to read.")
    return RemoteRun.from_launch(launch).progress()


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
        reason = ". ".join(part for part in ("stop requested" if state == "stopped" else None, quota) if part) or None
        return _journal.finish(home, id, runner_pid, state, exit_code=outcome.exit_code, session_id=outcome.session, reason=reason, remote_cleanup=True, remote_collected=True)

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
