# A verified launcher owns a launched session. Manual Codex recovery still checks the selected PID.

import os
from pathlib import Path

import psutil

from legion.core._process import WINDOWS, owner_process, process_info
from legion.core._stop_event import CODEX_LAUNCH_ENV, session_launch
from legion.services.repository._lease import LeaseError, take

WINDOWS_PROCESS_LIST = """Get-CimInstance Win32_Process -Filter "Name LIKE 'codex%'" | Select-Object ProcessId,ParentProcessId,CreationDate,CommandLine"""
POSIX_PROCESS_LIST = "ps -eo pid,ppid,lstart,args | grep '[c]odex'"
CODEX_VALUE_OPTIONS = frozenset(
    {
        "-a",
        "--ask-for-approval",
        "-c",
        "--config",
        "-C",
        "--cd",
        "-i",
        "--image",
        "-m",
        "--model",
        "-p",
        "--profile",
        "-s",
        "--sandbox",
        "--add-dir",
        "--disable",
        "--enable",
        "--local-provider",
    }
)
CODEX_FLAGS = frozenset({"--dangerously-bypass-approvals-and-sandbox", "--full-auto", "--no-alt-screen", "--oss", "--search"})


def take_for_session(repo: Path, tool: str | None, account: str | None, process_id: int | None, *, home: Path) -> str:
    launch = session_launch(home)
    if launch is not None:
        tool = launch.tool if tool is None else tool
        account = launch.account if account is None else account
        if process_id is not None and process_id != launch.process.pid:
            raise LeaseError("The Legion launcher owns this session's lease. Omit --process-id.")
        return take(repo, tool, account, owner=(launch.process.pid, launch.started_at))
    codex = tool == "codex" or bool(os.environ.get("CODEX_THREAD_ID") or os.environ.get(CODEX_LAUNCH_ENV))
    if tool is None or account is None:
        refusal = "Pass --tool and --account, or start the session with the Legion launcher."
        raise LeaseError(f"{refusal} {_codex_recovery()}" if codex else refusal)
    try:
        process = owner_process() if process_id is None else process_info(process_id)
    except LookupError as error:
        if codex:
            raise _codex_refusal("cannot find the Codex session process") from error
        raise LeaseError(str(error)) from error
    if process is None:
        raise LeaseError("lease owner process is not running")
    is_codex = process.name.lower().startswith("codex")
    if is_codex:
        _check_codex_process(process.pid)
    if process_id is None and (is_codex or codex):
        raise _codex_refusal("cannot verify a Legion Codex launch")
    return take(repo, tool, account, owner=(process.pid, process.started_at))


def _check_codex_process(pid: int) -> None:
    try:
        command_line = psutil.Process(pid).cmdline()
    except psutil.Error:
        command_line = []
    if not command_line:
        raise _codex_refusal(f"cannot read the command line of Codex process {pid}")
    daemon = _is_app_server(command_line[1:])
    if daemon is None:
        raise _codex_refusal(f"cannot identify the Codex subcommand for process {pid}")
    if daemon:
        raise _codex_refusal(f"pid {pid} is the Codex app-server daemon and cannot hold the lease")


def _is_app_server(arguments: list[str]) -> bool | None:
    # Only inspect the subcommand position. Later words can be prompt text.
    if "app-server" not in arguments:
        return False
    args = iter(arguments)
    for arg in args:
        if arg == "--":
            return False
        if not arg.startswith("-"):
            return arg == "app-server"
        option, equals, _ = arg.partition("=")
        if option in CODEX_VALUE_OPTIONS:
            if not equals and next(args, None) is None:
                return None
        elif option not in CODEX_FLAGS and arg[:2] not in CODEX_VALUE_OPTIONS:
            return None
    return False


def _codex_refusal(reason: str) -> LeaseError:
    return LeaseError(f"{reason}. {_codex_recovery()}")


def _codex_recovery() -> str:
    command = WINDOWS_PROCESS_LIST if WINDOWS else POSIX_PROCESS_LIST
    return (
        f"Run `{command}` to list processes. "
        "Find the interactive Codex process by its resume thread ID or by matching its parent and start time to the terminal. "
        "Use that PID with --process-id <pid>. If the match is ambiguous, ask the owner to identify the terminal. "
        "If no interactive process can be identified, leave the lease free."
    )
