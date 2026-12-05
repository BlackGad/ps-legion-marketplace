# Claim and finish a member dispatch using the detached runner's identity.

import json
import os
import sys
from pathlib import Path

import psutil

from legion.core._settings_io import SettingsError
from legion.services.accounts._launch import run_account_result
from legion.services.accounts._launchers import LauncherError
from legion.services.dispatch import _journal
from legion.services.dispatch._admit import (
    fingerprint,
    member_environment,
    review_unchanged,
    selected_account,
)
from legion.services.dispatch._journal import DispatchError
from legion.services.foundry._az import AzAccessToken, check_token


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
        if launch.get("security", "standard") != "standard":
            reason = "the Contained runner is not available in this build; no fallback to the host"
        elif agent is None or fingerprint(home, agent) != launch["fingerprint"]:
            reason = f"account {account} changed since dispatch; dispatch again"
        else:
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
    except (LauncherError, SettingsError, OSError, ValueError, _FoundrySignInError) as error:
        reason = " ".join(str(error).split())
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
    if state == "failed" and reason:
        print(reason, file=sys.stderr, flush=True)
    return exit_code if exit_code is not None else 1
