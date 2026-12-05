# Claim and finish a member dispatch using the detached runner's identity.

import json
import os
import shutil
import stat
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import psutil

from legion.core import _home
from legion.core._detach import DetachError
from legion.core._settings_io import SettingsError
from legion.services.accounts._launch import run_account_result, run_guest_member
from legion.services.accounts._launchers import LauncherError
from legion.services.dispatch import _contained_git, _contained_run, _journal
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
from legion.services.limits._readings import save_reading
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
            bundle: bool | SecurityError = False
            with _contained_run.ready(home, id, request, launch, folder) as guest:
                begun = datetime.now(UTC)
                with guest.stdin(launch["stdin"]) as source:
                    result = run_guest_member(
                        guest.command(agent.tool, launch["args"]),
                        home,
                        agent,
                        cwd=guest.exchange.root,
                        environment=guest.owner.environment(),
                        stdin=source,
                        launch_id=launch["launch_id"],
                    )
                exit_code, session_id, reason = result.code, result.session_id, result.stop_reason
                bundle = _guest_bundle(guest, exit_code, reason)
                _finish_guest(guest, request, repo, bundle, exit_code, reason)
            if agent.tool == "codex" and session_id and (reading := codex.member_reading(folder, session_id, begun)):
                save_reading(home, agent, *reading)
            if not guest.paths.token:
                _collect_contained(guest, request, repo, bundle)
            _discard_staging(guest.exchange.root, guest.target.worktree)
            state = "stopped" if reason else "failed" if exit_code else "done"
        elif level == "standard":
            result = run_account_result(
                agent,
                launch["args"],
                home,
                cwd=worktree,
                environment=member_environment(Path(request["brief"])),
                launch_id=launch["launch_id"],
                token_check=_token,
            )
            exit_code, session_id, reason = result.code, result.session_id, result.stop_reason
            state = "stopped" if reason else "failed" if exit_code else "done"
        else:
            reason = "the dispatch has an invalid security level"
    except (DetachError, DispatchError, LauncherError, SecurityError, SettingsError, _lease.LeaseError, OSError, ValueError, _FoundrySignInError) as error:
        failure = " ".join(str(error).split())
        if reason:
            reason = f"{reason}. {failure}"
            state = "stopped"
        else:
            reason = failure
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


def _guest_bundle(guest: _contained_run.Guest, exit_code: int, reason: str | None) -> bool | SecurityError:
    try:
        return guest.target.ref is not None and exit_code == 0 and not reason and guest.bundle_result()
    except SecurityError as error:
        return error


def _collect_contained(guest: _contained_run.Guest, request: _contained_run.RecordedRequest, repo: Path, bundle: bool | SecurityError) -> None:
    guest.collect(request)
    if isinstance(bundle, SecurityError):
        raise bundle
    if bundle:
        # Separate guest accounts can finish builds on different worktrees together.
        with _lease.guard(repo, timeout=30):
            _contained_git.import_result(guest.target, guest.exchange)


def _finish_guest(guest: _contained_run.Guest, request: _contained_run.RecordedRequest, repo: Path, bundle: bool | SecurityError, exit_code: int, reason: str | None) -> None:
    if not guest.paths.token or reason:
        guest.stop()
        return
    reusable = exit_code == 0 and not isinstance(bundle, SecurityError)
    guest.receive(bundle is True, clean=reusable)
    _collect_contained(guest, request, repo, bundle)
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
