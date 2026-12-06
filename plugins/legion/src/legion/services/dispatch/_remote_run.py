# Host-side SSH exchange for a worker run.

import json
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import (
    IO,
    Literal,
    NotRequired,
    Self,
    TypedDict,
)

from legion.core import _exchange_archive, _home, _settings_io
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
from legion.services.dispatch._admit import _require_lease, fingerprint, selected_account
from legion.services.dispatch._journal import DispatchError
from legion.services.limits import limit_reached_line, record_hit
from legion.services.limits.limit_probes import Measurement, ProbeError, probe_stdio
from legion.services.repository import _lease
from legion.services.workers._setup import _refusal

_PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)
SILENCE_SECONDS = 15 * 60


def silence_deadline(reply: str | None, last_counter: int, deadline: float, now: float) -> tuple[Literal["finished", "waiting", "lost"], int, float]:
    if reply == "finished":
        return "finished", last_counter, deadline
    if reply and reply.startswith("running "):
        counter = int(reply.removeprefix("running "))
        if counter > last_counter:
            return "waiting", counter, now + SILENCE_SECONDS
    return ("lost" if now >= deadline else "waiting"), last_counter, deadline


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
    stdin: bool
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

    def _call(self, verb: str, *operands: str, timeout: float = 30) -> bytes:
        try:
            reply = workers.run(self.worker, verb, _PROTOCOL, self.identity, self.token, *operands, timeout=timeout)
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
            spec.write_text(json.dumps({"args": launch["args"], "stdin": launch["stdin"], "mode": request["mode"]}), encoding="utf-8")
            objects = Path(scratch) / _exchange_archive.INPUT_PACK
            _exchange.pack_objects(target, objects)
            inbox = _attachments.inbox_path(home, launch.get("attachment_directory"))
            with tempfile.TemporaryFile(dir=scratch) as archive:
                _exchange.pack(home, archive, brief, objects, inbox=inbox, launch=spec)
                _exchange.send_archive(home, launch["launch_id"], call.command, archive, environment=call.environment, label=f"inputs to worker {self.worker}")

    def start(self, account: str) -> None:
        self._call("start", account)

    def state(self) -> str:
        reply = self._call("state").rstrip(b"\r\n")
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
        reply = self._call("stop", timeout=45).rstrip(b"\r\n")
        if reply not in {b"sealed", b"unknown"}:
            raise CollectError(f"worker {self.worker}: invalid stop reply.")
        return reply.decode("ascii")

    def discard(self) -> None:
        if self._call("discard").rstrip(b"\r\n") not in {b"discarded", b"skip: worker run (already done)", b"absent"}:
            raise CollectError(f"worker {self.worker}: invalid discard reply.")

    def progress(self) -> str:
        return self._call("progress").decode("utf-8", errors="replace")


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


def progress(home: Path, id: str) -> str:
    launch = json.loads(_row(home, id)["launch"])
    if "worker" not in launch:
        raise CollectError(f"dispatch {id} does not run on a remote worker.")
    if launch.get("remote") is None:
        raise CollectError(f"dispatch {id} has no remote progress to read.")
    return RemoteRun.from_launch(launch).progress()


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
        reason = ". ".join(part for part in ("stop requested" if state == "stopped" else None, quota) if part) or None
        return _journal.finish(home, id, runner_pid, state, exit_code=outcome.exit_code, session_id=outcome.session, reason=reason, remote_cleanup=True)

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
