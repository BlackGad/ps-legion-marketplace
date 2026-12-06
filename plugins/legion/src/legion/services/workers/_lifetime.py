import ctypes
import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

import psutil

_POLL_SECONDS = 0.02
_END_SECONDS = 5
_CREATE_SUSPENDED = 0x00000004
_JOB_BASIC_ACCOUNTING = 1
_JOB_EXTENDED_LIMITS = 9
_KILL_ON_JOB_CLOSE = 0x2000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION = 20
_PR_SET_CHILD_SUBREAPER = 36


class BreakawayDeniedError(OSError):
    pass


def start_detached(command: Sequence[str], *, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> subprocess.Popen[bytes]:
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB
    try:
        return subprocess.Popen(
            command,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            start_new_session=sys.platform != "win32",
        )
    except OSError as error:
        if sys.platform == "win32" and getattr(error, "winerror", None) == 5:
            raise BreakawayDeniedError("Windows did not let the member outlive the SSH session (job breakaway denied)") from error
        raise


@dataclass
class OwnedProcess:
    process: subprocess.Popen[bytes]
    _job: int | None = None
    _seen: set[psutil.Process] = field(default_factory=set)
    _observation_failed: bool = False
    _confirmed: bool | None = None

    def poll(self) -> int | None:
        # Observe before poll can reap the original parent.
        if sys.platform == "darwin":
            for parent in self._seen.copy():
                try:
                    if parent.is_running():
                        self._seen.update(parent.children(recursive=True))
                    else:
                        self._seen.discard(parent)
                except psutil.NoSuchProcess:
                    self._seen.discard(parent)
                except psutil.Error:
                    self._observation_failed = True
        return self.process.poll()


# Use in a dedicated supervisor. On Linux it owns and reaps every child of that process.
# Call poll while the tool runs so macOS can record descendants while they are visible.
@contextmanager
def own(
    command: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    stdin: int | IO[bytes] = subprocess.DEVNULL,
    stdout: int | IO[bytes] = subprocess.DEVNULL,
    stderr: int | IO[bytes] = subprocess.DEVNULL,
) -> Iterator[OwnedProcess]:
    if sys.platform.startswith("linux"):
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "could not supervise worker descendants")
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        start_new_session=sys.platform != "win32",
        creationflags=_CREATE_SUSPENDED if sys.platform == "win32" else 0,
    )
    owned = OwnedProcess(process)
    try:
        if sys.platform == "win32":
            owned._job = _assign_job(process.pid)
        elif sys.platform == "darwin":
            with suppress(psutil.NoSuchProcess):
                owned._seen.add(psutil.Process(process.pid))
        yield owned
    finally:
        if sys.platform == "win32" and owned._job is None:
            # Job setup failed before the child could run.
            with suppress(OSError, subprocess.TimeoutExpired):
                process.kill()
                process.wait(timeout=_END_SECONDS)
        else:
            try:
                if owned._confirmed is None:
                    end_and_confirm(owned)
            finally:
                if owned._job is not None:
                    _close_handle(owned._job)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()


def end_and_confirm(owned: OwnedProcess) -> bool:
    if owned._confirmed is not None:
        return owned._confirmed
    deadline = time.monotonic() + _END_SECONDS
    owned._confirmed = False
    with suppress(OSError, psutil.Error):
        if sys.platform == "win32":
            owned._confirmed = _end_windows(owned, deadline)
        elif sys.platform.startswith("linux"):
            owned._confirmed = _end_linux(owned.process, deadline)
        elif sys.platform == "darwin":
            owned._confirmed = _end_macos(owned, deadline)
    return owned._confirmed


# The timeout bounds execution. Allow up to _END_SECONDS more for writer shutdown.
def wait_bounded(owned: OwnedProcess, *, timeout: float) -> int:
    deadline = time.monotonic() + timeout
    code = owned.poll()
    while code is None and (remaining := deadline - time.monotonic()) > 0:
        time.sleep(min(_POLL_SECONDS, remaining))
        code = owned.poll()
    if not end_and_confirm(owned):
        raise OSError("worker writer shutdown could not be confirmed")
    if code is None:
        raise subprocess.TimeoutExpired(owned.process.args, timeout)
    return code


def _end_linux(process: subprocess.Popen[bytes], deadline: float) -> bool:
    assert sys.platform != "win32"
    children = Path("/proc/thread-self/children")
    while True:
        try:
            pid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return True
        if pid == process.pid:
            process.returncode = os.waitstatus_to_exitcode(status)
        if time.monotonic() >= deadline:
            return False
        if pid == 0:
            # Kill direct children, then repeat as their surviving children are adopted.
            for child in children.read_text(encoding="ascii").split():
                with suppress(ProcessLookupError):
                    os.kill(int(child), signal.SIGKILL)
            time.sleep(_POLL_SECONDS)


def _end_macos(owned: OwnedProcess, deadline: float) -> bool:
    assert sys.platform != "win32"
    group = owned.process.pid
    while True:
        owned.poll()
        try:
            os.killpg(group, signal.SIGKILL)
            group_empty = False
        except ProcessLookupError:
            group_empty = True
        except PermissionError:
            # Darwin can refuse to signal a group with only zombies. Wait for it to disappear.
            group_empty = False
        for process in owned._seen:
            with suppress(psutil.NoSuchProcess):
                process.kill()
        if group_empty and not owned._seen:
            # A writer that escaped through a parent gone between samples is outside this check.
            return not owned._observation_failed
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_SECONDS)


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


class _Accounting(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", wintypes.DWORD),
        ("TotalProcesses", wintypes.DWORD),
        ("ActiveProcesses", wintypes.DWORD),
        ("TotalTerminatedProcesses", wintypes.DWORD),
    ]


def _assign_job(pid: int) -> int:
    assert sys.platform == "win32"
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = ctypes.c_void_p
    kernel.OpenProcess.restype = ctypes.c_void_p
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = _ExtendedLimits()
        limits.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(ctypes.c_void_p(job), _JOB_EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        # PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_SUSPEND_RESUME
        process = kernel.OpenProcess(0x0100 | 0x0001 | 0x0800, False, pid)
        if not process:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not kernel.AssignProcessToJobObject(ctypes.c_void_p(job), ctypes.c_void_p(process)):
                raise ctypes.WinError(ctypes.get_last_error())
            if ctypes.WinDLL("ntdll").NtResumeProcess(ctypes.c_void_p(process)) != 0:
                raise OSError("could not start the worker process in its job")
        finally:
            _close_handle(process)
    except BaseException:
        _close_handle(job)
        raise
    return job


def _end_windows(owned: OwnedProcess, deadline: float) -> bool:
    assert sys.platform == "win32"
    assert owned._job is not None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = ctypes.c_void_p(owned._job)
    if not kernel.TerminateJobObject(handle, 1):
        return False
    accounting = _Accounting()
    while True:
        if not kernel.QueryInformationJobObject(handle, _JOB_BASIC_ACCOUNTING, ctypes.byref(accounting), ctypes.sizeof(accounting), None):
            return False
        if accounting.ActiveProcesses == 0 and owned.process.poll() is not None:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_SECONDS)


def _close_handle(handle: int) -> None:
    assert sys.platform == "win32"
    ctypes.WinDLL("kernel32").CloseHandle(ctypes.c_void_p(handle))


def administrator() -> bool:
    if sys.platform != "win32":
        return os.geteuid() == 0
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    security = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    token = ctypes.c_void_p()
    if not security.OpenProcessToken(ctypes.c_void_p(kernel.GetCurrentProcess()), _TOKEN_QUERY, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        elevated = wintypes.DWORD()
        size = wintypes.DWORD()
        if not security.GetTokenInformation(token, _TOKEN_ELEVATION, ctypes.byref(elevated), ctypes.sizeof(elevated), ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return bool(elevated.value)
    finally:
        kernel.CloseHandle(token)
