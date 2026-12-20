# Find a process's parent, name and start time.

import math
import os
import re
import sys
import time
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Optional

import psutil

from legion.core._home import resolve_directory, same_path

if sys.platform != "win32":
    import pwd

# Shells and launchers between an agent CLI and this process; matched without case and without ".exe".
SKIPPED_NAMES = frozenset({"pwsh", "powershell", "cmd", "sh", "bash", "zsh", "uv", "legion"})
WINDOWS = sys.platform == "win32"
STOP_SECONDS = 3.0
PYTHON_NAME = re.compile(r"python[0-9.]*")
_STDIO_WRAPPERS = {"legion", "uv", "uvx"}
_SHELLS = SKIPPED_NAMES - _STDIO_WRAPPERS | {"ash", "busybox", "csh", "dash", "fish", "ksh", "nu", "tcsh"}
# Linux and macOS derive a start time from the clock, so two reads can differ by a few milliseconds.
SAME_START_TOLERANCE = timedelta(milliseconds=500)


@dataclass(frozen=True)
class ProcessInfo:
    pid: int
    parent_pid: int
    name: str
    started_at: datetime


Lookup = Callable[[int], Optional[ProcessInfo]]


def same_start_time(first: datetime, second: datetime) -> bool:
    return abs(_as_utc(first) - _as_utc(second)) < SAME_START_TOLERANCE


def process_started_at(pid: int) -> Optional[datetime]:
    process = process_info(pid)
    return process.started_at if process else None


def matches_process(process: ProcessInfo, pid: int, started_at: datetime) -> bool:
    return process.pid == pid and (process.started_at == started_at if WINDOWS else same_start_time(process.started_at, started_at))


def live_process(pid: int, started_at: datetime) -> ProcessInfo | None:
    process = process_info(pid)
    return process if process and matches_process(process, pid, started_at) else None


def stdio_engine() -> ProcessInfo | None:
    for process in _live_parents(os.getpid(), process_info):
        name = _program(process.name)
        if name not in _STDIO_WRAPPERS and not PYTHON_NAME.fullmatch(name):
            return None if name in _SHELLS else process
    return None


# Return live parents, nearest first.
def ancestors(pid: int, lookup: Optional[Lookup] = None) -> list[ProcessInfo]:
    return list(_live_parents(pid, lookup or process_info))


def _live_parents(pid: int, lookup: Lookup) -> Iterator[ProcessInfo]:
    child = lookup(pid)
    seen = {pid}
    while child and child.parent_pid not in seen:
        parent = lookup(child.parent_pid)
        # Hand-built, reason: Windows start times are exact, but Linux and macOS clock rounding can make a same-tick parent appear slightly younger.
        # A parent younger than its child has a reused pid.
        if not parent or (parent.started_at > child.started_at and (WINDOWS or not same_start_time(parent.started_at, child.started_at))):
            break
        yield parent
        seen.add(parent.pid)
        child = parent


# The nearest ancestor that is not a shell or launcher; a chain of only shells is refused, since a shell may be short-lived.
def owner_process(pid: Optional[int] = None, lookup: Optional[Lookup] = None) -> ProcessInfo:
    chain = ancestors(os.getpid() if pid is None else pid, lookup)
    owner = next((process for process in chain if not is_skipped(process.name)), None)
    if owner is None:
        raise LookupError("cannot find the agent session process")
    return owner


def is_skipped(name: str) -> bool:
    name = name.lower().removesuffix(".exe")
    return name in SKIPPED_NAMES or PYTHON_NAME.fullmatch(name) is not None


def process_info(pid: int) -> Optional[ProcessInfo]:
    try:
        if pid <= 0 or not psutil.pid_exists(pid):
            return None
        process = psutil.Process(pid)
        if process.status() == psutil.STATUS_ZOMBIE:
            return None
        started = datetime.fromtimestamp(process.create_time(), UTC)
        name = process.name()
        try:
            parent_pid = process.ppid()
        except psutil.AccessDenied:
            parent_pid = 0
        if process.is_running():
            return ProcessInfo(pid, parent_pid, name, started)
    except (psutil.Error, OverflowError):
        pass
    return None


def _program(word: str) -> str:
    return Path(word).name.lower().removesuffix(".exe")


def _legion_arguments(argv: list[str]) -> list[str]:
    if not argv:
        return []
    program = _program(argv[0])
    args = argv[1:]
    if program == "legion":
        return args
    if not PYTHON_NAME.fullmatch(program):
        return []
    if args[:1] == ["-I"]:
        args = args[1:]
    if args[:2] == ["-m", "legion.cli"]:
        return args[2:]
    if args and _program(args[0]) == "legion":
        return args[1:]
    return []


def _wait_arguments(args: list[str]) -> tuple[str, str | None] | None:
    words = iter(args)
    home = None
    for word in words:
        if word == "wait":
            break
        option, equals, value = word.partition("=")
        if option != "--home":
            return None
        home = value if equals else next(words, None)
    else:
        return None

    id, timeout = None, None
    options = True
    for word in words:
        option, equals, value = word.partition("=")
        if options and word == "--":
            options = False
        elif options and option == "--timeout":
            try:
                timeout = float(value if equals else next(words, ""))
            except ValueError:
                return None
            if not math.isfinite(timeout) or timeout < 0:
                return None
        elif id is None and (not options or not word.startswith("-")):
            id = word
        else:
            return None
    return (id, home) if id is not None and timeout != 0 else None


def _wait_home(process: psutil.Process, explicit: str | None) -> Path:
    home = explicit
    if home is None:
        environment = process.environ()
        home = environment.get("LEGION_HOME")
        if not home:
            if sys.platform == "win32":
                home = environment.get("USERPROFILE")
                if home is None and "HOMEPATH" in environment:
                    home = environment.get("HOMEDRIVE", "") + environment["HOMEPATH"]
            else:
                home = environment.get("HOME")
                if home is None:
                    home = pwd.getpwuid(process.uids().real).pw_dir
    if home is None:
        raise LookupError("cannot determine the wait process home")
    path = Path(home)
    # Lexical on purpose: a path taken from another process is never resolved, so it cannot reach a link or a remote share.
    return Path(os.path.normpath(path if path.is_absolute() else Path(process.cwd()) / path))


def _owned_and_alive(process: psutil.Process) -> bool:
    # An owner that cannot be read is not shown to be this user.
    try:
        if sys.platform == "win32":
            mine = process.username().casefold() == psutil.Process().username().casefold()
        else:
            mine = process.uids().real == os.getuid()
        return mine and process.is_running()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False


def live_legion_waits(home: Path, ids: Collection[str], *, deadline: float) -> set[str]:
    home = resolve_directory(home)
    waiting = set()
    for process in psutil.process_iter():
        if time.monotonic() >= deadline:
            raise TimeoutError
        try:
            name = _program(process.name())
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        if name != "legion" and not PYTHON_NAME.fullmatch(name):
            continue
        try:
            if not _owned_and_alive(process):
                continue
            if not WINDOWS and process.status() == psutil.STATUS_ZOMBIE:
                continue
            if match := _wait_arguments(_legion_arguments(process.cmdline())):
                id, explicit_home = match
                if id in ids and same_path(home, _wait_home(process, explicit_home)):
                    waiting.add(id)
        except psutil.NoSuchProcess:
            continue
    return waiting


# Go on past a process that cannot be stopped, then report the first such failure.
def end_tree(child: psutil.Process) -> None:
    if not child.is_running():
        return
    failures: list[psutil.Error] = []

    def stop(processes: list[psutil.Process], action: str) -> None:
        for process in processes:
            try:
                getattr(process, action)()
            except psutil.NoSuchProcess:
                continue
            except psutil.Error as error:
                failures.append(error)

    try:
        tree = [*child.children(recursive=True), child]
    except psutil.NoSuchProcess:
        return
    stop(tree, "terminate")
    _, alive = psutil.wait_procs(tree, timeout=STOP_SECONDS)
    stop(alive, "kill")
    psutil.wait_procs(alive, timeout=STOP_SECONDS)
    if failures:
        raise failures[0]


def _as_utc(value: datetime) -> datetime:
    # A lock file value without an offset was written as UTC.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
