# Run commands with stdin closed, with live output or captured output and a timeout.

import ctypes
import os
import re
import shlex
import signal
import subprocess
import sys
import sysconfig
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from ctypes import wintypes
from pathlib import Path
from typing import Iterator, Optional

from pydantic import BaseModel, ConfigDict

from legion.core._home import resolve_directory, same_path

# After a timeout kill, how long to wait for the pipes to close; a process that left the tree can hold them.
DRAIN_SECONDS = 5


class CommandTimeoutError(Exception):
    pass


def display_command(words: Sequence[str]) -> str:
    return subprocess.list2cmdline(words) if sys.platform == "win32" else shlex.join(words)


def terminal_accepts(arguments: Sequence[str]) -> bool:
    # Terminal interprets literal semicolons as command separators.
    return all(";" not in argument for argument in arguments)


def hidden_creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def is_member(environment: Mapping[str, str]) -> bool:
    return environment.get("LEGION_ROLE", "").lower() == "member" or bool(environment.get("LEGION_TASK"))


def launch_environment() -> dict[str, str]:
    environment = os.environ.copy()
    environment.pop("VIRTUAL_ENV", None)
    environment.pop("__PYVENV_LAUNCHER__", None)
    environment.pop("UV_PROJECT_ENVIRONMENT", None)
    if sys.prefix != sys.base_prefix and "PATH" in environment:
        scripts = resolve_directory(Path(sysconfig.get_path("scripts")))
        environment["PATH"] = os.pathsep.join(entry for entry in environment["PATH"].split(os.pathsep) if not entry or not same_path(resolve_directory(Path(entry)), scripts))
    return environment


# A base interpreter can release the copied runtime after both the updater and
# the relaunched session unload it. Each supervisor owns one marker.
_SUPERVISE_RUNTIME = """
import errno
import os
import shutil
import subprocess
import sys
from pathlib import Path

marker = Path(sys.argv[1])
terminal = sys.argv[2] == "1"
command = sys.argv[3:]
try:
    if not terminal:
        raise SystemExit(subprocess.call(command))

    import pty

    pid, master = pty.fork()
    if pid == 0:
        try:
            os.execv(command[0], command)
        finally:
            os._exit(1)
    try:
        # Keep the controlling terminal alive without recording its output.
        while os.read(master, 4096):
            pass
    except OSError as error:
        if error.errno != errno.EIO:
            raise
    finally:
        os.close(master)
        _, status = os.waitpid(pid, 0)
    raise SystemExit(os.waitstatus_to_exitcode(status))
finally:
    marker.unlink(missing_ok=True)
    if not any(marker.parent.glob("*.runtime")):
        shutil.rmtree(marker.parent, ignore_errors=True)
"""


def supervise_runtime(marker: Path, command: list[str], *, terminal: bool = False) -> list[str]:
    marker.touch()
    base_python = getattr(sys, "_base_executable", sys.executable)
    return [base_python, "-I", "-c", _SUPERVISE_RUNTIME, str(marker), str(int(terminal)), *command]


class RunResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    exit_code: int
    output: str
    error: str
    timed_out: bool


CommandReport = Callable[[Sequence[str], RunResult | None], None]
_command_budget: ContextVar[tuple[float | None, CommandReport | None, float | None]] = ContextVar("command_budget", default=(None, None, None))


# Bound each child command and keep its raw output away from progress callbacks.
# With total_seconds, all commands together must finish by then; the last one is cut short.
@contextmanager
def bound_commands(seconds: float, report: CommandReport | None = None, total_seconds: float | None = None) -> Iterator[None]:
    deadline = None if total_seconds is None else time.monotonic() + total_seconds
    token = _command_budget.set((seconds, report, deadline))
    try:
        yield
    finally:
        _command_budget.reset(token)


def _remaining(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise CommandTimeoutError("Commands ran out of time")
    return remaining


def _native_command(command: str, arguments: Sequence[str]) -> str | list[str]:
    words = [command, *arguments]
    if sys.platform == "win32" and Path(command).suffix.lower() in {".cmd", ".bat"}:
        return _cmd_line(words)
    return words


def run_foreground(command: str, arguments: Sequence[str]) -> int:
    # Keep the terminal on stdout and stderr so the program can draw its own progress.
    return subprocess.run(_native_command(command, arguments), stdin=subprocess.DEVNULL, check=False).returncode


def _start_command(command: str, arguments: Sequence[str], env: Mapping[str, str] | None, cwd: Path | None, live: bool, report: CommandReport | None) -> subprocess.Popen[bytes]:
    try:
        return subprocess.Popen(
            _native_command(command, arguments),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if live else subprocess.PIPE,
            env=env,
            cwd=cwd,
            start_new_session=sys.platform != "win32",
            # Suspended until it is in the job, so no process it starts can escape the timeout.
            creationflags=hidden_creation_flags() | (_CREATE_SUSPENDED if sys.platform == "win32" else 0),
        )
    except OSError:
        if report is not None:
            report([command, *arguments], None)
        raise


# Return exit code -1 and timed_out when the timeout kills the process tree.
# A .cmd or .bat runs through cmd.exe with every character kept literal; a line break cannot pass and raises ValueError.
def run_command(
    command: str,
    arguments: Sequence[str],
    timeout: Optional[float] = None,
    env: Optional[Mapping[str, str]] = None,
    cwd: Optional[Path] = None,
    *,
    progress: Callable[[str], None] | None = None,
) -> RunResult:
    limit, report, deadline = _command_budget.get()
    if limit is not None:
        remaining = _remaining(deadline)
        limit = limit if remaining is None else min(limit, remaining)
        timeout = limit if timeout is None else min(timeout, limit)
        progress = None
    if progress is not None and timeout is not None:
        raise ValueError("Live output requires a command without a timeout")
    process = _start_command(command, arguments, env, cwd, progress is not None, report)
    job = None
    if sys.platform == "win32":
        try:
            job = _windows_job(process.pid)
        except OSError:
            process.kill()
            process.communicate()
            raise
    try:
        if progress is not None:
            assert process.stdout is not None
            with process.stdout:
                for line in process.stdout:
                    progress(_text(line).rstrip("\r\n"))
            return RunResult(exit_code=process.wait(), output="", error="", timed_out=False)
        try:
            output, error = process.communicate(timeout=timeout)
            timed_out = False
        except subprocess.TimeoutExpired:
            _kill_tree(process, job)
            try:
                output, error = process.communicate(timeout=DRAIN_SECONDS)
            except subprocess.TimeoutExpired:
                # A descendant can still hold the pipes after the first stop; try the tree again.
                _kill_tree(process, job)
                try:
                    output, error = process.communicate(timeout=DRAIN_SECONDS)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
                    output, error = b"", b""
            timed_out = True
    except BaseException:
        _kill_tree(process, job)
        process.wait()
        raise
    finally:
        if job:
            _close_job(job)
    result = RunResult(exit_code=process.returncode if limit is not None or not timed_out else -1, output=_text(output), error=_text(error), timed_out=timed_out)
    if report is not None:
        report([command, *arguments], result)
    if timed_out and limit is not None:
        raise CommandTimeoutError("Child command timed out")
    # A command that returned after the total deadline still ends the check with the timeout.
    _remaining(deadline)
    return result


# cmd.exe reads the whole line: quotes keep & | < > ^ literal, /v:off keeps !, and %cd:~,% (an empty
# slice of a variable that always exists) stops %NAME% expansion. Backslashes before a quote are doubled for the C runtime.
def _cmd_line(parts: Sequence[str]) -> str:
    quoted = []
    for part in parts:
        if "\n" in part or "\r" in part:
            raise ValueError("cmd.exe cannot pass a line break in an argument")
        doubled = re.sub(r'(\\+)(?="|\Z)', r"\1\1", part)
        quoted.append('"' + doubled.replace('"', '""').replace("%", "%%cd:~,%") + '"')
    return f'"{os.environ.get("COMSPEC", "cmd.exe")}" /d /v:off /s /c "{" ".join(quoted)}"'


def _text(data: bytes) -> str:
    # Children (legion, uv, agent CLIs) write UTF-8; the console code page would garble it.
    return data.decode("utf-8", errors="replace")


def _kill_tree(process: subprocess.Popen[bytes], job: Optional[int]) -> None:
    # The job or process group still contains descendants after the original child exits.
    if sys.platform == "win32":
        if not job or not ctypes.WinDLL("kernel32").TerminateJobObject(ctypes.c_void_p(job), 1):
            process.kill()
        return
    # The child leads its own session, so its process group holds every descendant that did not leave it.
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError:
        # macOS answers EPERM for a group of only zombies when the exit races the timeout; a live leader is a real denial.
        if process.poll() is None:
            raise


_CREATE_SUSPENDED = 0x00000004
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_TERMINATE = 0x0001
_PROCESS_SUSPEND_RESUME = 0x0800
_JOB_EXTENDED_LIMITS = 9
_KILL_ON_JOB_CLOSE = 0x2000


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimits),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


# Put the suspended process in a job, so a timeout can end its children after their parent exits, then let it run.
def _windows_job(pid: int, *, kill_on_close: bool = False) -> int:
    assert sys.platform == "win32"
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.CloseHandle.argtypes = (ctypes.c_void_p,)
    ntdll = ctypes.WinDLL("ntdll")
    ntdll.NtResumeProcess.argtypes = (ctypes.c_void_p,)
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError("could not create a job for the process")
    try:
        if kill_on_close:
            limits = _ExtendedLimits()
            limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
            if not kernel32.SetInformationJobObject(ctypes.c_void_p(job), _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise OSError("could not make the job end its processes on close")
        process = kernel32.OpenProcess(_PROCESS_SET_QUOTA | _PROCESS_TERMINATE | _PROCESS_SUSPEND_RESUME, False, pid)
        if not process:
            raise OSError("could not put the process in a job")
        try:
            if not _assign_to_job(job, process):
                raise OSError("could not put the process in a job")
            if ntdll.NtResumeProcess(process) != 0:
                raise OSError("could not start the process in its job")
        finally:
            kernel32.CloseHandle(process)
    except BaseException:
        _close_job(job)
        raise
    return job


def _assign_to_job(job: int, process: int) -> bool:
    assert sys.platform == "win32"
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.AssignProcessToJobObject.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    return bool(kernel32.AssignProcessToJobObject(job, process))


def _close_job(job: int) -> None:
    assert sys.platform == "win32"
    ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(job))
