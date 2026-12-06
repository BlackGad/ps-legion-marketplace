# Claim and finish a member dispatch using the detached runner's identity.

import json
import os
import shutil
import stat
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import psutil

from legion.core import _home
from legion.core._detach import DetachError
from legion.core._settings_io import SettingsError
from legion.core._settings_models import Agent
from legion.services.accounts._launch import run_account_result, run_guest_member
from legion.services.accounts._launchers import LauncherError
from legion.services.dispatch import (
    _attachments,
    _contained_git,
    _contained_run,
    _journal,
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


def run_dispatch(home: Path, id: str) -> int:
    row = _journal.get(home, id)
    pid = os.getpid()
    if row is None or not _journal.claim(home, id, pid, psutil.Process(pid).create_time()):
        print(f"dispatch {id} could not claim the run", file=sys.stderr)
        return 0
    request, launch = json.loads(row["request"]), json.loads(row["launch"])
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
            directory = launch.get("attachment_directory")
            inbox = _attachments.inbox_path(home, Path(request["repo"]), worktree, directory) if directory is not None else None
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
        if reason or isinstance(error, _contained_run.AttachmentTransferStoppedError):
            state = "stopped"
        reason = ". ".join(part for part in (reason, failure) if part)
    # The last limit hit stays in the final line next to any other reason.
    if hit.line and hit.line not in (reason or ""):
        reason = ". ".join(part for part in (reason, hit.line) if part)
    checkout = None
    if request["mode"] == "review":
        try:
            checkout = "unchanged" if review_unchanged(worktree, launch["commit"]) else "changed"
        except DispatchError:
            checkout = "changed"
    try:
        if not _journal.finish(home, id, pid, state, exit_code=exit_code, session_id=session_id, reason=reason, checkout=checkout):
            raise DispatchError("the runner no longer holds the claim")
    except (DispatchError, OSError, ValueError) as error:
        print(f"dispatch {id} finished {state} (exit {exit_code}), but could not record it: {error}", file=sys.stderr)
        return 1
    if reason and state == "failed":
        print(reason, file=sys.stderr, flush=True)
    return exit_code or (1 if state == "failed" else 0)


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
    guest.receive(bundle, clean=reusable)
    guest.collect(request)
    if failure is not None:
        raise failure
    if bundle:
        # Separate guest accounts can finish builds on different worktrees together.
        with _lease.guard(repo, timeout=30):
            _contained_git.import_result(guest.target, guest.exchange)
    guest.reusable = reusable


def _discard_staging(root: Path, worktree: Path) -> None:
    temp = worktree / ".legion" / "temp"
    if not _home.owner_path_safe(root, worktree) or not _home.is_under(_home.resolve_directory(root), _home.resolve_directory(temp)):
        return
    try:
        shutil.rmtree(root, onexc=partial(_unlink_readonly, root))
    except OSError:
        print("Could not remove the Contained staging folder from worktree temp.", file=sys.stderr, flush=True)


def _unlink_readonly(root: Path, function: Callable[..., object], name: str, error: BaseException) -> None:
    # Git for Windows leaves read-only objects. Only retry a regular, unlinked file owned by this staging tree.
    path = Path(name)
    if sys.platform != "win32" or function is not os.unlink or not isinstance(error, PermissionError) or not _home.owner_path_safe(path, root):
        raise error
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise error
    path.chmod(stat.S_IWRITE)
    path.unlink()
