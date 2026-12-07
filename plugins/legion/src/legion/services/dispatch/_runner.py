# Claim and finish a member dispatch using the detached runner's identity.

import json
import os
import sys
import time
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from threading import Event
from typing import IO, Literal, Protocol

import psutil

from legion.core import _home, _stop_event
from legion.core._detach import DetachError
from legion.core._settings_io import SettingsError
from legion.core._settings_models import Agent
from legion.services.accounts._launch import run_account_result, run_guest_member
from legion.services.accounts._launchers import LauncherError
from legion.services.dispatch import (
    _attachments,
    _contained_git,
    _contained_run,
    _exchange,
    _journal,
    _remote_run,
)
from legion.services.dispatch._admit import (
    _require_lease,
    fingerprint,
    guest_account,
    member_environment,
    review_unchanged,
    selected_account,
)
from legion.services.dispatch._exchange import CollectError
from legion.services.dispatch._journal import DispatchError
from legion.services.dispatch._security import SecurityError
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.limits import check_account, limit_reached_line
from legion.services.limits.limit_probes import Measurement
from legion.services.repository import _lease


SILENCE_SECONDS = 15 * 60


class Placement(Protocol):
    @property
    def location(self) -> str: ...
    @property
    def cleanup_label(self) -> str: ...
    @property
    def worker_identity(self) -> str | None: ...
    def probe(self, agent: Agent, cwd: Path, deadline: float) -> Measurement: ...
    def stage(self, home: Path, commit: str, launch_id: str, archive: IO[bytes]) -> None: ...
    def start(self, account: str) -> None: ...
    def state(self, *, deadline: float | None = None) -> str: ...
    def stop(self) -> Literal["sealed", "unknown"]: ...
    def result(self, archive: IO[bytes]) -> None: ...
    def discard(self) -> None: ...
    def progress(self) -> str: ...


def _placement(launch: Mapping[str, str]) -> Placement | None:
    if "worker" in launch:
        return _remote_run.RemoteRun(launch["worker"], launch["identity"], launch["run_token"])
    return None


class _FoundrySignInError(Exception):
    pass


def _token() -> AzAccessToken:
    try:
        return check_token(login=False, timeout=30)
    except (ValueError, OSError):
        raise _FoundrySignInError("foundry sign-in needed: run az login, then dispatch again") from None


def run_dispatch(home: Path, id: str, *, monotonic: Callable[[], float] = time.monotonic) -> int:
    row = _journal.get(home, id)
    pid = os.getpid()
    if row is None or not _journal.claim(home, id, pid, psutil.Process(pid).create_time()):
        print(f"dispatch {id} could not claim the run", file=sys.stderr)
        return 0
    request, launch = json.loads(row["request"]), json.loads(row["launch"])
    if placement := _placement(launch):
        return _run_exchange(home, id, pid, request, launch, placement, monotonic)
    account = request["account"]
    worktree = Path(request["worktree"])
    state, exit_code, session_id, reason = "failed", None, None, None
    hit = _LimitHit(home, id, pid)
    try:
        try:
            agent = selected_account(home, account)
        except SettingsError:
            agent = None
        level = launch.get("security", "standard")
        if agent is None or fingerprint(home, agent) != launch["fingerprint"]:
            reason = f"account {account} changed since dispatch; dispatch again"
        elif level == "contained":
            repo = Path(request["repo"])
            folder = guest_account(home, agent, repo, worktree)
            with _contained_run.ready(home, id, request, launch, folder) as guest:
                reset = _guest_block(home, agent, guest, request.get("model"))
                if reset:
                    hit(limit_reached_line(account, reset), True)
                else:
                    with guest.stdin(launch["stdin"]) as source:
                        result = run_guest_member(
                            guest.command(agent.tool, launch["args"]),
                            home,
                            agent,
                            cwd=guest.exchange.root,
                            environment=guest.owner.environment(),
                            stdin=source,
                            launch_id=launch["launch_id"],
                            on_hit=hit,
                        )
                    exit_code, session_id, reason = result.code, result.session_id, result.stop_reason
                    _finish_guest(guest, request, repo, exit_code == 0 and not hit.terminal, reason)
            _discard_staging(guest.exchange.root, guest.target.worktree)
            state = _end_state(reason, exit_code, hit.terminal)
        elif level == "standard":
            inbox = _attachments.inbox_path(home, launch.get("attachment_directory"))
            result = run_account_result(
                agent,
                launch["args"],
                home,
                cwd=worktree,
                environment=member_environment(Path(request["brief"]), inbox),
                launch_id=launch["launch_id"],
                token_check=_token,
                on_hit=hit,
            )
            exit_code, session_id, reason = result.code, result.session_id, result.stop_reason
            state = _end_state(reason, exit_code, hit.terminal)
        else:
            reason = "the dispatch has an invalid security level"
    except (DetachError, DispatchError, LauncherError, SecurityError, SettingsError, _lease.LeaseError, _attachments.AttachmentError, OSError, ValueError, _FoundrySignInError) as error:
        failure = " ".join(str(error).split())
        if reason or isinstance(error, _exchange.AttachmentTransferStoppedError):
            state = "stopped"
        reason = ". ".join(part for part in (reason, failure) if part)
    # The last limit hit stays in the final line next to any other reason.
    if hit.line and hit.line not in (reason or ""):
        reason = ". ".join(part for part in (reason, hit.line) if part)
    checkout = _review_checkout(worktree, launch["commit"]) if request["mode"] == "review" else None
    try:
        if not _journal.finish(home, id, pid, state, exit_code=exit_code, session_id=session_id, reason=reason, checkout=checkout):
            raise DispatchError("the runner no longer holds the claim")
    except (DispatchError, OSError, ValueError) as error:
        print(f"dispatch {id} finished {state} (exit {exit_code}), but could not record it: {error}", file=sys.stderr)
        return 1
    if reason and state == "failed":
        print(reason, file=sys.stderr, flush=True)
    return exit_code or (1 if state == "failed" else 0)


def _review_checkout(worktree: Path, commit: str) -> str:
    try:
        return "unchanged" if review_unchanged(worktree, commit) else "changed"
    except DispatchError:
        return "changed"


def _run_exchange(home: Path, id: str, pid: int, request: Mapping[str, str], launch: _exchange.Launch, placement: Placement, monotonic: Callable[[], float]) -> int:
    account = request["account"]
    changed = f"account {account} changed since dispatch; dispatch again"

    def current_account() -> Agent:
        agent = selected_account(home, account)
        if agent is None or fingerprint(home, agent) != launch["fingerprint"]:
            raise DispatchError(changed)
        return agent

    launch_id = launch["launch_id"]
    stop = Event()
    try:
        agent = current_account()
        print(f"Checking limits on {account} on {placement.location}...", file=sys.stderr, flush=True)
        probe = partial(placement.probe, agent, Path(request["worktree"]))
        reading = check_account(home, agent, model=request.get("model"), guest_probe=probe, worker_identity=placement.worker_identity)
        agent = current_account()
        reset = reading.reset_at
    except (DispatchError, SettingsError, StopIteration, OSError, ValueError):
        return _finish_exchange(home, id, pid, "failed", changed, clear_pending=True)
    if reset:
        return _finish_exchange(home, id, pid, "failed", limit_reached_line(account, reset), clear_pending=True)
    if _stop_event.stop_raised(home, pid=pid, launch_id=launch_id):
        return _finish_exchange(home, id, pid, "stopped", "stop requested before staging", clear_pending=True)
    with _stop_event.registered(home, account=(agent.tool, account, "member")), _stop_event.watching(home, stop.set, wait_for_stop=True, launch_id=launch_id):
        try:
            with _exchange.input_archive(home, request, launch) as archive:
                placement.stage(home, launch["commit"], launch_id, archive)
        except (DispatchError, _attachments.AttachmentError, OSError, ValueError):
            return _finish_exchange(home, id, pid, "failed", f"{placement.location}: the member did not start", settlement_cleanup=True)
        if _stop_event.stop_raised(home, pid=pid, launch_id=launch_id):
            stop.set()
        return _wait_exchange(home, id, pid, account, placement, stop, launch_id, monotonic)


def _finish_exchange(home: Path, id: str, pid: int, state: str, reason: str, *, settlement_cleanup: bool = False, clear_pending: bool = False) -> int:
    print(reason, file=sys.stderr, flush=True)
    if not _journal.finish(home, id, pid, state, exit_code=None, reason=reason, settlement_cleanup=settlement_cleanup, clear_pending=clear_pending):
        print(f"dispatch {id} could not record the outcome because the runner no longer holds the claim", file=sys.stderr)
        return 1
    return int(state == "failed")


def _collect_exchange(home: Path, id: str, pid: int, placement: Placement, stop_requested: Callable[[], bool]) -> int:
    try:
        print(collect_result(home, id, placement, runner_pid=pid, stop_requested=stop_requested), file=sys.stderr, flush=True)
    except (DispatchError, _lease.LeaseError, OSError, ValueError) as error:
        reason = " ".join(str(error).split())
        row = _journal.get(home, id)
        if row is not None and row["state"] == "running":
            return _finish_exchange(home, id, pid, "stopped" if stop_requested() else "lost", f"{reason}. Run legion collect {id} to settle it.")
        # The outcome may already be durable even when discard failed.
        print(f"{reason} Run legion collect {id} to finish cleanup.", file=sys.stderr, flush=True)
    row = _journal.get(home, id)
    return (row["exit_code"] or int(row["state"] == "failed")) if row is not None else 1


def _wait_exchange(home: Path, id: str, pid: int, account: str, placement: Placement, stop: Event, launch_id: str, monotonic: Callable[[], float]) -> int:
    def stop_requested() -> bool:
        return stop.is_set() or _stop_event.stop_raised(home, pid=pid, launch_id=launch_id)

    last_beat = datetime.now(UTC)
    deadline = monotonic() + SILENCE_SECONDS
    if not stop_requested():
        print(f"Starting member on {placement.location}...", file=sys.stderr, flush=True)
        # An interrupted reply cannot tell us whether the worker started. Only state is safe to retry.
        with suppress(CollectError):
            placement.start(account)
    counter = 0
    while not stop_requested():
        reply = None
        now = monotonic()
        if now < deadline:
            with suppress(CollectError):
                reply = placement.state(deadline=deadline)
            now = monotonic()
        if stop_requested():
            break
        state, seen, deadline = silence_deadline(reply, counter, deadline, now)
        if state == "finished":
            return _collect_exchange(home, id, pid, placement, stop_requested)
        if state == "lost":
            reason = f"no heartbeat from {placement.location} since {last_beat.isoformat(timespec='seconds')}; legion collect {id} later, or legion collect {id} --abandon"
            return _finish_exchange(home, id, pid, "lost", reason)
        if seen > counter:
            counter = seen
            last_beat = datetime.now(UTC)
        stop.wait(min(10, deadline - now))
    with suppress(CollectError):
        if placement.stop() == "sealed":
            return _collect_exchange(home, id, pid, placement, lambda: True)
    return _finish_exchange(home, id, pid, "stopped", f"the member may still run on {placement.location}; legion collect {id} settles it")


def silence_deadline(reply: str | None, last_counter: int, deadline: float, now: float) -> tuple[Literal["finished", "waiting", "lost"], int, float]:
    if reply == "finished":
        return "finished", last_counter, deadline
    if reply and reply.startswith("running "):
        counter = int(reply.removeprefix("running "))
        if counter > last_counter:
            return "waiting", counter, now + SILENCE_SECONDS
    return ("lost" if now >= deadline else "waiting"), last_counter, deadline


def _row(home: Path, id: str) -> _journal.Row:
    row = _journal.get(home, id)
    if row is None:
        raise DispatchError(f"unknown dispatch {id}")
    return row


def progress(home: Path, id: str) -> str:
    launch = json.loads(_row(home, id)["launch"])
    placement = _placement(launch)
    if placement is None:
        raise CollectError(f"dispatch {id} does not run on a remote worker.")
    if launch.get("remote") is None:
        raise CollectError(f"dispatch {id} has no remote progress to read.")
    return placement.progress()


def _settle(
    home: Path,
    id: str,
    directory: Path,
    row: _journal.Row,
    placement: Placement,
    *,
    runner_pid: int | None = None,
    stop_requested: Callable[[], bool] = lambda: False,
) -> str:
    account = json.loads(row["request"])["account"]

    def record(outcome: _exchange.Outcome, stopped: bool) -> bool:
        quota = limit_reached_line(account, outcome.reset_at) if outcome.hit else None
        if runner_pid is None:
            return _journal.finish_late(home, id, row["state"], succeeded=outcome.succeeded, exit_code=outcome.exit_code, session_id=outcome.session, quota=quota)
        state = "stopped" if stopped or outcome.stopped else ("done" if outcome.succeeded else "failed")
        reason = ". ".join(part for part in ("stop requested" if state == "stopped" else None, quota) if part) or None
        return _journal.finish(home, id, runner_pid, state, exit_code=outcome.exit_code, session_id=outcome.session, reason=reason, settlement_cleanup=True, result_collected=True)

    return _exchange.settle(home, id, directory, row, receive=placement.result, record=record, discard=placement.discard, stop_requested=stop_requested)


def _repo(row: _journal.Row) -> Path:
    return _home.resolve_directory(Path(json.loads(row["request"])["repo"]))


def collect_result(home: Path, id: str, placement: Placement, *, runner_pid: int, stop_requested: Callable[[], bool] = lambda: False) -> str:
    with _exchange.settlement_lock(home, id) as directory, _lease.guard(_repo(_row(home, id)), timeout=30):
        row = _row(home, id)
        phase = json.loads(row["launch"]).get("remote")
        if row["runner_pid"] != runner_pid or (row["state"] != "running" and phase not in (None, "cleanup")):
            raise DispatchError(f"dispatch {id} changed during collection")
        return _settle(home, id, directory, row, placement, runner_pid=runner_pid, stop_requested=stop_requested)


def _abandon(home: Path, id: str, placement: Placement, row: _journal.Row) -> str:
    try:
        stopped = placement.stop()
    except CollectError:
        stopped = None
    if stopped == "sealed":
        raise CollectError(f"dispatch {id} has a result ready; run legion collect {id}")

    reason = ". ".join(filter(None, (row["reason"], "abandoned by the owner")))
    if not _journal.abandon_result(home, id, f"{reason}; {placement.cleanup_label} not confirmed"):
        raise DispatchError(f"dispatch {id} changed during abandonment")
    if stopped is not None:
        try:
            placement.discard()
        except CollectError:
            pass
        else:
            if not _journal.confirm_abandon_cleanup(home, id, f"{reason}; {placement.cleanup_label} done"):
                raise DispatchError(f"dispatch {id} changed during abandonment")
            return f"abandoned: dispatch {id}; {placement.cleanup_label} done"
    return f"abandoned: dispatch {id}; {placement.cleanup_label} not confirmed"


def collect(home: Path, id: str, *, abandon: bool = False, codex_thread: str | None = None) -> str:
    with _exchange.settlement_lock(home, id) as directory:
        repo = _repo(_row(home, id))
        with _lease.guard(repo):
            _require_lease(repo, codex_thread, "collect")
            _journal.reconcile(home, recover_contained=False, dispatch_id=id)
            row = _row(home, id)
        launch = json.loads(row["launch"])
        phase = launch.get("remote")
        placement = _placement(launch)
        if placement is None:
            raise CollectError(f"dispatch {id} does not run on a remote worker.")
        running = f"dispatch {id} is still running on {placement.location}; try again later."
        if row["state"] in _journal.ACTIVE:
            raise CollectError(running, exit_code=5)
        if phase is None:
            return _exchange.settlement_status(id, row)
        if phase == "pending" and row["state"] not in ("lost", "stopped"):
            raise CollectError(f"dispatch {id} has an invalid remote phase or state.")
        if phase == "pending" and not abandon:
            state = placement.state()
            if state.startswith("running "):
                raise CollectError(running, exit_code=5)
            if state != "finished":
                raise CollectError(f"the outcome of dispatch {id} on {placement.location} cannot be known; legion collect {id} --abandon gives it up.")

        with _lease.guard(repo):
            _require_lease(repo, codex_thread, "collect")
            if phase == "pending" and abandon:
                return _abandon(home, id, placement, row)
            return _settle(home, id, directory, row, placement)


def _guest_block(home: Path, agent: Agent, guest: _contained_run.Guest, model: str | None) -> datetime | None:
    if selected_account(home, agent.id) != agent:
        raise SecurityError(f"account {agent.id} changed since dispatch; dispatch again")
    print(f"Checking limits on {agent.id} in the Contained guest...", file=sys.stderr, flush=True)
    reading = check_account(home, agent, model=model, guest_probe=partial(guest.probe, agent.tool))
    if selected_account(home, agent.id) != agent:
        raise SecurityError(f"account {agent.id} changed since dispatch; dispatch again")
    return reading.reset_at


# The latest limit hit line is kept on the run while it works and in its final reason; any terminal hit fails the work.
@dataclass
class _LimitHit:
    home: Path
    id: str
    pid: int
    line: str | None = None
    terminal: bool = False

    def __call__(self, line: str, terminal: bool) -> None:
        self.line, self.terminal = line, self.terminal or terminal
        try:
            recorded = _journal.record_quota(self.home, self.id, self.pid, line)
        except (DispatchError, OSError, ValueError):
            recorded = False
        if not recorded:
            print(f"legion: could not record the limit hit for dispatch {self.id}", file=sys.stderr, flush=True)


def _end_state(reason: str | None, exit_code: int | None, terminal_hit: bool) -> str:
    return "stopped" if reason else "failed" if exit_code or terminal_hit else "done"


def _finish_guest(guest: _contained_run.Guest, request: _contained_run.RecordedRequest, repo: Path, succeeded: bool, reason: str | None) -> None:
    if reason:
        guest.stop()
        return
    failure = None
    bundle = False
    try:
        bundle = guest.target.ref is not None and succeeded and guest.bundle_result()
    except SecurityError as error:
        failure = error
    reusable = succeeded and failure is None
    with guest.receive(bundle, clean=reusable) as result:
        result.publish_outputs(guest.target.worktree, report=request["report"], fallback=request["fallback"], stdout=request["stdout"])
        if failure is not None:
            raise failure
        if bundle:
            # Separate guest accounts can finish builds on different worktrees together.
            with _lease.guard(repo, timeout=30):
                _exchange.import_checked(guest.target, result.folder / _contained_git.RESULT_BUNDLE)
    guest.reusable = reusable


def _discard_staging(root: Path, worktree: Path) -> None:
    temp = worktree / ".legion" / "temp"
    if not _home.owner_path_safe(root, worktree) or not _home.is_under(_home.resolve_directory(root), _home.resolve_directory(temp)):
        return
    try:
        _exchange.remove_scratch(root, worktree)
    except (DispatchError, OSError):
        print("Could not remove the Contained staging folder from worktree temp.", file=sys.stderr, flush=True)
