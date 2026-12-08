import ctypes
import os
import signal
import subprocess
import sys
import time
from collections import defaultdict, deque
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

import psutil

from legion.core import _run

_POLL_SECONDS = 0.02
_MACOS_OBSERVE_SECONDS = 0.25
_END_SECONDS = 5
_JOB_BASIC_ACCOUNTING = 1
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION = 20
_PR_SET_CHILD_SUBREAPER = 36


class BreakawayDeniedError(OSError):
    pass


def start_detached(command: Sequence[str], *, cwd: Path | None = None, env: Mapping[str, str] | None = None) -> subprocess.Popen[bytes]:
    flags = 0
    if sys.platform == "win32":
        # A hidden console, not DETACHED_PROCESS: every console program the member starts would open its own window.
        flags = _run.hidden_creation_flags() | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_BREAKAWAY_FROM_JOB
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
        if sys.platform == "win32" and getattr(error, "winerror", None) == 5 and _in_windows_job():
            raise BreakawayDeniedError("Windows did not let the member outlive the SSH session (job breakaway denied)") from error
        raise


def _in_windows_job() -> bool:
    assert sys.platform == "win32"
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    in_job = wintypes.BOOL()
    return bool(kernel.IsProcessInJob(ctypes.c_void_p(kernel.GetCurrentProcess()), None, ctypes.byref(in_job)) and in_job.value)


@dataclass
class OwnedProcess:
    process: subprocess.Popen[bytes]
    _job: int | None = None
    _seen: set[psutil.Process] = field(default_factory=set)
    _observation_failed: bool = False
    _confirmed: bool | None = None
    _last_observed: float | None = None

    def poll(self, *, force: bool = False) -> int | None:
        # Observe before poll can reap the original parent.
        if sys.platform == "darwin":
            now = time.monotonic()
            if force or self._last_observed is None or now - self._last_observed >= _MACOS_OBSERVE_SECONDS:
                self._last_observed = now
                self._observe_macos()
        return self.process.poll()

    def _observe_macos(self) -> None:
        pending: deque[psutil.Process] = deque()
        for parent in self._seen.copy():
            try:
                if parent.is_running():
                    pending.append(parent)
                else:
                    self._seen.discard(parent)
            except psutil.NoSuchProcess:
                self._seen.discard(parent)
            except psutil.Error:
                self._observation_failed = True
        if not self._seen:
            return

        by_parent: dict[int, list[psutil.Process]] = defaultdict(list)
        # A recycled PID may still have a cached Process from a previous snapshot.
        psutil.process_iter.cache_clear()
        for process in psutil.process_iter():
            try:
                by_parent[process.ppid()].append(process)
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                if process in self._seen:
                    self._observation_failed = True

        while pending:
            parent = pending.popleft()
            children = by_parent.pop(parent.pid, [])
            if not children:
                continue
            parent_created = self._macos_creation_time(parent)
            if parent_created is None:
                continue
            for child in children:
                child_created = self._macos_creation_time(child)
                # The parent PID in the snapshot may have been reused.
                if child_created is None or child_created < parent_created:
                    continue
                self._seen.add(child)
                pending.append(child)

    def _macos_creation_time(self, process: psutil.Process) -> float | None:
        try:
            return process.create_time()
        except psutil.NoSuchProcess:
            return None
        except psutil.AccessDenied:
            if process in self._seen:
                self._observation_failed = True
            return None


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
        creationflags=_run._CREATE_SUSPENDED if sys.platform == "win32" else 0,
    )
    owned = OwnedProcess(process)
    try:
        if sys.platform == "win32":
            owned._job = _run._windows_job(process.pid, kill_on_close=True)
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
                    _run._close_job(owned._job)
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
        raise OSError("writer shutdown could not be confirmed")
    if code is None:
        raise subprocess.TimeoutExpired(owned.process.args, timeout)
    return code


def _end_linux(process: subprocess.Popen[bytes], deadline: float) -> bool:
    assert sys.platform != "win32"
    tasks = Path("/proc/self/task")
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
            # Adopted descendants may belong to a different thread than the original child.
            children: set[str] = set()
            for task_children in tasks.glob("*/children"):
                with suppress(FileNotFoundError, ProcessLookupError):
                    children.update(task_children.read_text(encoding="ascii").split())
            for child in children:
                with suppress(ProcessLookupError):
                    os.kill(int(child), signal.SIGKILL)
            time.sleep(_POLL_SECONDS)


def _end_macos(owned: OwnedProcess, deadline: float) -> bool:
    assert sys.platform != "win32"
    group = owned.process.pid
    owned.poll(force=True)
    while True:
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
        owned.poll(force=True)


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
