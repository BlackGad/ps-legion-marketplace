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
    fingerprint,
    guest_account,
    member_environment,
    review_unchanged,
    selected_account,
)
from legion.services.dispatch._journal import DispatchError
from legion.services.dispatch._security import SecurityError
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.limits import (
    active_block,
    check_account,
    limit_reached_line,
    save_reading,
)
from legion.services.limits.limit_probes import codex
from legion.services.repository import _lease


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
    if "worker" in launch:
        return _run_remote(home, id, pid, request, launch, monotonic)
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
                reset = _guest_block(home, agent, guest)
                begun = datetime.now(UTC)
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
            _save_guest_reading(home, agent, folder, session_id, begun)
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


def _run_remote(home: Path, id: str, pid: int, request: Mapping[str, str], launch: _remote_run.RemoteLaunch, monotonic: Callable[[], float]) -> int:
    remote = _remote_run.RemoteRun.from_launch(launch)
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
        print(f"Checking limits on {account} on worker {remote.worker}...", file=sys.stderr, flush=True)
        probe = partial(_remote_run.probe_account, remote.worker, remote.identity, agent, Path(request["worktree"]))
        reading = check_account(home, agent, guest_probe=probe, worker_identity=remote.identity)
        agent = current_account()
        now = time.time()
        reset = active_block(home, agent, now=now)
        if (fresh := reading.reset_at) is not None and fresh.timestamp() > now and (reset is None or fresh > reset):
            reset = fresh
    except (DispatchError, SettingsError, StopIteration, OSError, ValueError):
        return _finish_remote(home, id, pid, "failed", changed, clear_pending=True)
    if reset:
        return _finish_remote(home, id, pid, "failed", limit_reached_line(account, reset), clear_pending=True)
    if _stop_event.stop_raised(home, pid=pid, launch_id=launch_id):
        return _finish_remote(home, id, pid, "stopped", "stop requested before staging", clear_pending=True)
    with _stop_event.registered(home, account=(agent.tool, account, "member")), _stop_event.watching(home, stop.set, wait_for_stop=True, launch_id=launch_id):
        try:
            remote.stage(home, request, launch)
        except (DispatchError, _attachments.AttachmentError, OSError, ValueError):
            return _finish_remote(home, id, pid, "failed", f"worker {remote.worker}: the member did not start", remote_cleanup=True)
        if _stop_event.stop_raised(home, pid=pid, launch_id=launch_id):
            stop.set()
        return _wait_remote(home, id, pid, account, remote, stop, monotonic)


def _finish_remote(home: Path, id: str, pid: int, state: str, reason: str, *, remote_cleanup: bool = False, clear_pending: bool = False) -> int:
    print(reason, file=sys.stderr, flush=True)
    if not _journal.finish(home, id, pid, state, exit_code=None, reason=reason, remote_cleanup=remote_cleanup, clear_pending=clear_pending):
        print(f"dispatch {id} could not record the outcome because the runner no longer holds the claim", file=sys.stderr)
        return 1
    return int(state == "failed")


def _collect_remote(home: Path, id: str, pid: int, *, stopped: bool = False) -> int:
    try:
        print(_remote_run.collect_result(home, id, runner_pid=pid, stopped=stopped), file=sys.stderr, flush=True)
    except (DispatchError, _lease.LeaseError, OSError, ValueError) as error:
        reason = " ".join(str(error).split())
        row = _journal.get(home, id)
        if row is not None and row["state"] == "running":
            return _finish_remote(home, id, pid, "stopped" if stopped else "lost", f"{reason}. Run legion collect {id} to settle it.")
        # The outcome may already be durable even when discard failed.
        print(f"{reason} Run legion collect {id} to finish cleanup.", file=sys.stderr, flush=True)
    row = _journal.get(home, id)
    return (row["exit_code"] or int(row["state"] == "failed")) if row is not None else 1


def _wait_remote(home: Path, id: str, pid: int, account: str, remote: _remote_run.RemoteRun, stop: Event, monotonic: Callable[[], float]) -> int:
    last_beat = datetime.now(UTC)
    deadline = monotonic() + _remote_run.SILENCE_SECONDS
    if not stop.is_set():
        print(f"Starting member on worker {remote.worker}...", file=sys.stderr, flush=True)
        # An interrupted reply cannot tell us whether the worker started. Only state is safe to retry.
        with suppress(_remote_run.CollectError):
            remote.start(account)
    counter = 0
    while not stop.is_set():
        reply = None
        now = monotonic()
        if now < deadline:
            with suppress(_remote_run.CollectError):
                reply = remote.state(deadline=deadline)
            now = monotonic()
        if stop.is_set():
            break
        state, seen, deadline = _remote_run.silence_deadline(reply, counter, deadline, now)
        if state == "finished":
            return _collect_remote(home, id, pid)
        if state == "lost":
            reason = f"no heartbeat from worker {remote.worker} since {last_beat.isoformat(timespec='seconds')}; legion collect {id} later, or legion collect {id} --abandon"
            return _finish_remote(home, id, pid, "lost", reason)
        if seen > counter:
            counter = seen
            last_beat = datetime.now(UTC)
        stop.wait(min(10, deadline - now))
    with suppress(_remote_run.CollectError):
        if remote.stop() == "sealed":
            return _collect_remote(home, id, pid, stopped=True)
    return _finish_remote(home, id, pid, "stopped", f"the member may still run on worker {remote.worker}; legion collect {id} settles it")


def _guest_block(home: Path, agent: Agent, guest: _contained_run.Guest) -> datetime | None:
    if selected_account(home, agent.id) != agent:
        raise SecurityError(f"account {agent.id} changed since dispatch; dispatch again")
    print(f"Checking limits on {agent.id} in the Contained guest...", file=sys.stderr, flush=True)
    check_account(home, agent, guest_probe=partial(guest.probe, agent.tool))
    if selected_account(home, agent.id) != agent:
        raise SecurityError(f"account {agent.id} changed since dispatch; dispatch again")
    return active_block(home, agent)


def _save_guest_reading(home: Path, agent: Agent, folder: Path, session_id: str | None, begun: datetime) -> None:
    if agent.tool == "codex" and session_id and (reading := codex.member_reading(folder, session_id, begun)):
        save_reading(home, agent, *reading)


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
