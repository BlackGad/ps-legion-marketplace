# Taking the lease from a command: the chosen process must be a session, never the Codex app-server daemon.
# Release does not use this module, so a lease the daemon already holds can still be released.

import os
from pathlib import Path
from typing import Optional

import psutil

from legion.core._process import (
    WINDOWS,
    ProcessInfo,
    owner_process,
    process_info,
)
from legion.core._stop_event import ancestor_account
from legion.services.repository._lease import LeaseError, take

WINDOWS_PROCESS_LIST = """Get-CimInstance Win32_Process -Filter "Name LIKE 'codex%'" | Select-Object ProcessId,ParentProcessId,CreationDate,CommandLine"""
POSIX_PROCESS_LIST = "ps -eo pid,ppid,lstart,args | grep '[c]odex'"
UNREADABLE_REFUSAL = "cannot read the command line of Codex process {pid}; pass --process-id <the Codex session process id>"


def take_for_session(repo: Path, tool: Optional[str], account: Optional[str], process_id: Optional[int] = None, *, home: Path | None = None) -> str:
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
        process = process_info(process_id)
        if process is None:
            raise LeaseError("lease owner process is not running")
    if _is_codex(process.name):
        command_line = _command_line(process.pid)
        if not command_line:
            raise LeaseError(UNREADABLE_REFUSAL.format(pid=process.pid))
        if command_line[1:2] == ["app-server"]:
            session = _resumed_session() if process_id is None and tool == "codex" else None
            if session is None:
                raise LeaseError(_app_server_refusal(process.pid))
            process = session
    return take(repo, tool, account, owner=process)


def _is_codex(name: str) -> bool:
    return name.lower().startswith("codex")


def _command_line(pid: int) -> list[str]:
    try:
        return psutil.Process(pid).cmdline()
    except psutil.Error:
        return []


def _resumed_session() -> ProcessInfo | None:
    thread = os.environ.get("CODEX_THREAD_ID")
    if not thread:
        return None
    # A shared server's parent can be another client. Match the exact resume argument instead.
    match = None
    for candidate in psutil.process_iter():
        try:
            if not _is_codex(candidate.name()):
                continue
            process = process_info(candidate.pid)
            if process is None or candidate.cmdline()[1:3] != ["resume", thread] or not candidate.is_running():
                continue
        except psutil.Error:
            continue
        if match is not None:
            return None
        match = process
    return match


def _app_server_refusal(pid: int) -> str:
    command = WINDOWS_PROCESS_LIST if WINDOWS else POSIX_PROCESS_LIST
    return (
        f"pid {pid} is the Codex app-server daemon and cannot hold the lease. Run `{command}` to list processes. "
        "Find the interactive Codex process by its resume thread ID or the terminal and time it was started. "
        "Use that PID with --process-id <pid>. If no interactive process can be identified, leave the lease free."
    )
