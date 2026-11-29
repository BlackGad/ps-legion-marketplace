# Start an overseer or member in its own account's config folder and track the run.

import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from contextlib import suppress
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import IO, Optional

import psutil

from legion.core import _process, _settings_io, _stop_event
from legion.core._home import home_path
from legion.core._run import _cmd_line
from legion.services.accounts._account_command import account_command
from legion.services.accounts._launchers import LauncherError
from legion.services.foundry.copilot import write_provider
from legion.services.limits._readings import save_reading
from legion.services.limits.limit_probes import claude, codex


# True when this process is in the terminal's foreground group: a Ctrl+C typed there reached the account's program too.
def _foreground() -> bool:
    if sys.platform == "win32":
        return False
    try:
        with open("/dev/tty", "rb") as terminal:
            return os.tcgetpgrp(terminal.fileno()) == os.getpgrp()
    except OSError:
        return False


# A session or thread id as the tools print it, such as "session id: <uuid>" or {"session_id": "<uuid>"}.
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SESSION_ID = re.compile(rf"(?:session|thread)[ _-]?id\W{{1,4}}({UUID})", re.IGNORECASE)
CODEX_SESSION = re.compile(rf"session id: ({UUID})", re.IGNORECASE)
READER_SECONDS = 5


# Copies what the account's program prints to ours unchanged, and keeps the last session id it printed.
def _copy(stream: IO[bytes], sink: IO[bytes], session: list[str], codex_session: list[str] | None) -> None:
    for line in stream:
        sink.write(line)
        sink.flush()
        text = line.decode("utf-8", errors="replace")
        if codex_session is not None and not codex_session and (match := CODEX_SESSION.fullmatch(text.strip())):
            codex_session.append(match[1].lower())
        ids = SESSION_ID.findall(text)
        if ids:
            session[:] = [ids[-1]]


# A terminal stays attached to the program itself; a redirected stream passes through legion, which reads the session id from it.
def _start_readers(
    child: "subprocess.Popen[bytes]",
    session: list[str],
    codex_session: list[str] | None,
    read_claude: Callable[[IO[bytes], IO[bytes]], None] | None,
) -> list[threading.Thread]:
    readers: list[threading.Thread] = []
    for stream, sink in ((child.stdout, sys.stdout), (child.stderr, sys.stderr)):
        if stream is not None:
            if sink is sys.stdout and read_claude is not None:
                reader = threading.Thread(target=read_claude, args=(stream, sink.buffer), daemon=True)
            else:
                reader = threading.Thread(target=_copy, args=(stream, sink.buffer, session, codex_session if sink is sys.stderr else None), daemon=True)
            reader.start()
            readers.append(reader)
    return readers


# The stop event ends the account's process tree by pid.
def _end_child(child: psutil.Process | None) -> None:
    print("legion: stopped for an update; continue from the handoff afterwards", file=sys.stderr, flush=True)
    if child is not None:
        try:
            _process.end_tree(child)
        except psutil.Error as error:
            print(f"legion: could not stop the account process tree: {error}", file=sys.stderr, flush=True)


# On POSIX a SIGINT or SIGTERM sent to legion's own process is passed on.
def _wait(child: "subprocess.Popen[bytes]") -> int:
    def forward(number: int, _frame: object) -> None:
        if number == signal.SIGINT and _foreground():
            return
        with suppress(ProcessLookupError):
            child.send_signal(number)

    names = [signal.SIGINT, signal.SIGTERM] if sys.platform != "win32" else []
    previous = {number: signal.signal(number, forward) for number in names}
    try:
        while True:
            try:
                code = child.wait()
                # A tool killed by a signal gives -signal; a shell reports 128 + signal.
                return 128 - code if code < 0 else code
            except KeyboardInterrupt:
                if sys.platform != "win32":
                    raise
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


# Runs the account in this terminal and returns its exit code; Ctrl+C goes to the account's program, not to legion.
# While it runs, this process is registered for the stop event. When the program prints a session id, it is repeated
# on stderr at the end, so the overseer can record it and resume the session later.
def run_account(account: str, arguments: list[str], home: Path, *, cwd: Optional[Path] = None, environment: Optional[Mapping[str, str]] = None) -> int:
    agent = next((item for item in _settings_io.load(home).agents if item.id == account), None)
    if agent is None:
        raise LauncherError(f"unknown account '{account}'")
    command = account_command(agent, home)
    child_env = command.environment(environment)
    member = child_env.get("LEGION_ROLE", "").lower() == "member"
    registration = (agent.tool, agent.id, "member") if member else (agent.tool, agent.id)
    stream_json = "--output-format=stream-json" in arguments or ("--output-format", "stream-json") in pairwise(arguments)
    claude_stream = claude.MemberStream() if member and agent.tool == "claude" and stream_json else None
    codex_session: list[str] | None = [] if member and agent.tool == "codex" and agent.provider is None else None
    path = command.provider_file[0] if command.provider_file else None
    ready = threading.Event()
    identity: psutil.Process | None = None
    stopped = False

    def stop() -> None:
        nonlocal stopped
        ready.wait()
        stopped = True
        _end_child(identity)

    try:
        with _stop_event.registered(home, stop, wait_for_stop=True, account=registration):
            try:
                if command.provider_file:
                    write_provider(*command.provider_file)
                if command.notice:
                    print(command.notice, flush=True)
                line: str | list[str] = command.words(arguments)
                if sys.platform == "win32" and Path(line[0]).suffix.lower() in (".cmd", ".bat"):
                    line = _cmd_line(line)
                stdout = None if sys.stdout.isatty() and claude_stream is None else subprocess.PIPE
                stderr = None if sys.stderr.isatty() and codex_session is None else subprocess.PIPE
                started = datetime.now(UTC)
                child = subprocess.Popen(line, cwd=cwd, env=child_env, stdout=stdout, stderr=stderr)
                with suppress(psutil.NoSuchProcess):
                    identity = psutil.Process(child.pid)
            finally:
                ready.set()
            session: list[str] = []
            readers = _start_readers(child, session, codex_session, claude_stream.read if claude_stream else None)
            code = _wait(child)
            for reader in readers:
                reader.join(READER_SECONDS)
            session_id = session[0] if session else None
            reading = None
            if claude_stream:
                if claude_stream.result:
                    result = claude_stream.result
                    sys.stdout.buffer.write((result if result.endswith("\n") else result + "\n").encode("utf-8"))
                    sys.stdout.buffer.flush()
                session_id = claude_stream.session_id or session_id
                reading = claude_stream.reading
            elif codex_session:
                session_id = codex_session[0]
                folder = home_path(agent.config_dir, home)
                reading = codex.member_reading(folder, session_id, started)
            if reading is not None:
                save_reading(home, agent, *reading)
            if session_id:
                print(f"legion: session id {session_id}", file=sys.stderr, flush=True)
        return 0 if stopped else code
    finally:
        if path is not None:
            path.unlink(missing_ok=True)
