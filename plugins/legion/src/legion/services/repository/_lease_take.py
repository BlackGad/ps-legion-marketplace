# Taking the lease from a command: the chosen process must be a session, never the Codex app-server daemon.
# Release does not use this module, so a lease the daemon already holds can still be released.

import os
from pathlib import Path
from typing import Optional

import psutil

from legion.core._process import ProcessInfo, owner_process, process_info
from legion.core._launch_record import LAUNCH_ID, requesting_launch
from legion.core._stop_event import ancestor_account
from legion.services.repository._lease import LeaseError, take

APP_SERVER_REFUSAL = "pid {pid} is the Codex app-server daemon, not your session; pass --process-id <the Codex session process id>"
UNREADABLE_REFUSAL = "cannot read the command line of Codex process {pid}; pass --process-id <the Codex session process id>"


def take_for_session(repo: Path, tool: Optional[str], account: Optional[str], process_id: Optional[int] = None, *, home: Path | None = None) -> str:
    if LAUNCH_ID in os.environ:
        launch = requesting_launch(home) if home is not None else None
        if launch is None:
            raise LeaseError("Start or resume this session through Legion to take the lease.")
        if (tool is not None and tool != launch.tool) or (account is not None and account != launch.account):
            raise LeaseError("the tool or account does not match this launch")
        return take(repo, launch.tool, launch.account, launch=launch)
    if tool is None or account is None:
        identity = ancestor_account(home) if home is not None else None
        if identity is None:
            raise LeaseError("Pass --tool and --account, or start the session with the Legion launcher.")
        launched_tool, launched_account = identity
        tool = launched_tool if tool is None else tool
        account = launched_account if account is None else account
    if process_id is None:
        try:
            process = owner_process()
        except LookupError as error:
            raise LeaseError(str(error)) from error
    else:
        # A pid that is not running is left to take, which reports it.
        process = process_info(process_id)
    if process is not None:
        _refuse_app_server(process)
    return take(repo, tool, account, process_id=process_id if process is None else process.pid)


def _refuse_app_server(process: ProcessInfo) -> None:
    if not process.name.lower().removesuffix(".exe").startswith("codex"):
        return
    try:
        command_line = psutil.Process(process.pid).cmdline()
    except psutil.Error:
        command_line = []
    if not command_line:
        raise LeaseError(UNREADABLE_REFUSAL.format(pid=process.pid))
    if command_line[1:2] == ["app-server"]:
        raise LeaseError(APP_SERVER_REFUSAL.format(pid=process.pid))
