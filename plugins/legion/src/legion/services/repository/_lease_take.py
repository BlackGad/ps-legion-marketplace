# Taking the lease from a command: the chosen process must be a session, never the Codex app-server daemon.
# Release does not use this module, so a lease the daemon already holds can still be released.

from pathlib import Path
from typing import Optional

import psutil

from legion.core._process import (
    WINDOWS,
    ProcessInfo,
    owner_process,
    process_info,
)
from legion.core._stop_event import (
    ancestor_account,
    codex_launch,
    codex_launch_override,
)
from legion.services.repository._lease import LeaseError, take

WINDOWS_PROCESS_LIST = """Get-CimInstance Win32_Process -Filter "Name LIKE 'codex%'" | Select-Object ProcessId,ParentProcessId,CreationDate,CommandLine"""
POSIX_PROCESS_LIST = "ps -eo pid,ppid,lstart,args | grep '[c]odex'"
UNREADABLE_REFUSAL = "cannot read the command line of Codex process {pid}; pass --process-id <the Codex session process id>"


def take_for_session(repo: Path, tool: Optional[str], account: Optional[str], process_id: Optional[int] = None, *, home: Path | None = None) -> str:
    lookup_error = None
    try:
        process = owner_process() if process_id is None else process_info(process_id)
    except LookupError as error:
        process = None
        lookup_error = error
    launch = None
    if home is not None and (process is None or _is_codex(process.name)):
        launch = codex_launch(home)
    if tool is None or account is None:
        identity = ("codex", launch[1]) if launch is not None else None
        if identity is None and home is not None:
            identity = ancestor_account(home)
        if identity is None:
            raise LeaseError("Pass --tool and --account, or start the session with the Legion launcher.")
        launched_tool, launched_account = identity
        tool = launched_tool if tool is None else tool
        account = launched_account if account is None else account
    if process_id is None and launch is not None:
        process = _launched_client(launch[0], launch[2])
    if process is None:
        if lookup_error is not None:
            raise LeaseError(str(lookup_error)) from lookup_error
        raise LeaseError("lease owner process is not running")
    if _is_codex(process.name):
        command_line = _command_line(process.pid)
        if not command_line:
            raise LeaseError(UNREADABLE_REFUSAL.format(pid=process.pid))
        if _is_app_server(command_line):
            raise LeaseError(_app_server_refusal(process.pid))
    return take(repo, tool, account, owner=process)


def _is_codex(name: str) -> bool:
    return name.lower().startswith("codex")


def _command_line(pid: int) -> list[str]:
    try:
        return psutil.Process(pid).cmdline()
    except psutil.Error:
        return []


def _is_app_server(command_line: list[str]) -> bool:
    # Codex accepts global overrides before the subcommand.
    args = iter(command_line[1:])
    for arg in args:
        if arg in ("-c", "--config", "--enable", "--disable"):
            next(args, None)
        elif not arg.startswith(("-c", "--config=", "--enable=", "--disable=")):
            return arg == "app-server"
    return False


def _launched_client(launcher: psutil.Process, launch_id: str) -> ProcessInfo:
    # The launcher can have cmd, PowerShell or Node shims between it and the interactive client.
    override = codex_launch_override(launch_id)
    matches: list[ProcessInfo] = []
    try:
        children = launcher.children(recursive=True)
    except psutil.Error:
        children = []
    for child in children:
        try:
            process = process_info(child.pid)
            if process is None or not _is_codex(process.name):
                continue
            command_line = child.cmdline()
            if override in command_line[1:] and not _is_app_server(command_line) and child.is_running():
                matches.append(process)
        except psutil.Error:
            continue
    if len(matches) == 1:
        return matches[0]
    raise LeaseError("cannot identify the Codex client started by Legion; pass --process-id explicitly")


def _app_server_refusal(pid: int) -> str:
    command = WINDOWS_PROCESS_LIST if WINDOWS else POSIX_PROCESS_LIST
    return (
        f"pid {pid} is the Codex app-server daemon and cannot hold the lease. Run `{command}` to list processes. "
        "Find the interactive Codex process by its resume thread ID or the terminal and time it was started. "
        "Use that PID with --process-id <pid>. If no interactive process can be identified, leave the lease free."
    )
