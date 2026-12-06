import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Literal

import psutil
from pydantic import BaseModel, ConfigDict

from legion.core import _exchange_archive as exchange
from legion.core import _home
from legion.core._attachment_inbox import INBOX
from legion.core._atomic_write import AtomicWriteError, atomic_write_bytes
from legion.core._run import _native_command, launch_environment
from legion.core._settings_models import Agent
from legion.services.accounts import _accounts, _launchers
from legion.services.accounts._account_command import reported_session_id, valid_session_id
from legion.services.dispatch._contained_git import git_command, result_bundle_args
from legion.services.limits._hit import Hit, stderr_hit
from legion.services.limits.limit_probes.claude import ClaudeStream
from legion.services.workers import _lifetime

STAGED = "staged"
STARTED = "started"
SUPERVISOR = "supervisor"
HEARTBEAT = "heartbeat"
STOP = "stop"
RESULT = "result"
PROGRESS = "progress.log"
PROGRESS_BYTES = 64 * 1024
POLL_SECONDS = 0.1
_BEAT_SECONDS = 60
_UNKNOWN = "unknown"
_LIMIT = exchange.MAX_REPORT_BYTES


class _Launch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    args: list[str]
    stdin: bool
    mode: Literal["build", "review"]


def environment(home: Path) -> dict[str, str]:
    parent = launch_environment()
    names = ("PATH", "SYSTEMROOT", "TEMP", "TMP", "PATHEXT", "COMSPEC", "APPDATA", "LOCALAPPDATA") if sys.platform == "win32" else ("PATH",)
    env = {name: parent[name] for name in names if name in parent}
    env["HOME"] = str(home)
    if sys.platform == "win32":
        env["USERPROFILE"] = str(home)
    return env


def _regular(root: Path, path: Path) -> bool:
    if not _home.owner_path_safe(path, root):
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _read(root: Path, name: str, size: int) -> bytes:
    path = root / name
    if not _regular(root, path):
        return b""
    with path.open("rb") as source:
        return source.read(size)


def state(root: Path) -> str:
    sealed = root / RESULT
    if _regular(root, sealed / exchange.RESULT_MANIFEST):
        return "finished"
    if not (root / STARTED).exists():
        return "staged" if root.is_dir() else "absent"
    try:
        pid, started = json.loads(_read(root, SUPERVISOR, 128))
        if type(pid) is int and pid > 0 and type(started) in (float, int):
            process = psutil.Process(pid)
            if process.create_time() == started and process.is_running() and process.status() != psutil.STATUS_ZOMBIE:
                counter = _read(root, HEARTBEAT, 32).strip()
                return f"running {int(counter) if counter.isdigit() else 0}"
    except (ValueError, TypeError, psutil.Error):
        pass
    return "finished" if _regular(root, sealed / exchange.RESULT_MANIFEST) else "unknown"


def write_result(root: Path, target: IO[bytes]) -> None:
    exchange.write_output_archive(root / RESULT, target, exchange.RESULT_LIMITS)


def write_progress(root: Path, target: IO[bytes]) -> None:
    path = root / PROGRESS
    skipped, data = _tail(path, PROGRESS_BYTES) if _regular(root, path) else (0, b"")
    target.write(f"skipped {skipped} bytes\n".encode("ascii"))
    target.write(data.decode("utf-8", errors="replace").encode("utf-8"))


def _tail(path: Path, limit: int) -> tuple[int, bytes]:
    with path.open("rb") as source:
        size = os.fstat(source.fileno()).st_size
        skipped = max(0, size - limit)
        source.seek(skipped)
        return skipped, source.read(size - skipped)


@dataclass
class _Stream:
    source: IO[bytes]
    consume: Callable[[bytes], None]
    line: bytearray = field(default_factory=bytearray)
    truncated: bool = False

    def copy(self, progress: IO[bytes], *, final: bool = False) -> bool:
        while data := self.source.read(PROGRESS_BYTES):
            progress.write(data)
            *lines, last = data.split(b"\n")
            for part in lines:
                self._append(part)
                self._finish_line()
            self._append(last)
            # During the run, give the other stream and the lifetime poll a turn.
            if not final:
                return True
        if final and (self.line or self.truncated):
            self._finish_line()
        return False

    def _append(self, data: bytes) -> None:
        if not self.truncated:
            if len(self.line) + len(data) > _LIMIT:
                self.line.clear()
                self.truncated = True
            else:
                self.line.extend(data)

    def _finish_line(self) -> None:
        self.consume(bytes(self.line) if not self.truncated else b"[line exceeds stream limit]")
        self.line.clear()
        self.truncated = False


def _bundle(repo: Path, admitted: str, destination: Path) -> None:
    if not _home.owner_path_safe(repo, repo.parent):
        raise ValueError("worker repository path contains a link")
    ref = f"refs/heads/{exchange.RESULT_BRANCH}"
    command, env = git_command(repo, "rev-parse", "--verify", ref, isolated=True)
    result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False)
    if result.returncode or result.stdout.decode("ascii").strip() == admitted:
        return
    exchange.git(repo, *result_bundle_args(admitted, str(destination)), stderr=subprocess.DEVNULL)
    if destination.stat().st_size > exchange.RESULT_LIMITS[exchange.RESULT_BUNDLE]:
        raise ValueError("worker result bundle exceeds the exchange limit")


def _seal(root: Path, *, code: int | None, stopped: bool = False, session: str | None = None, hit: str | None = None, admitted: str | None = None, failure: str | None = None) -> None:
    partial = root / "result.partial"
    partial.mkdir(0o700)
    if failure:
        (partial / exchange.RESULT_STDERR).write_bytes(f"{failure}\n".encode())
    else:
        for name in exchange.RESULT_REPORTS:
            source = root / "out" / name
            if _regular(root, source) and source.stat().st_size <= exchange.RESULT_LIMITS[name]:
                shutil.copyfile(source, partial / name)
        for name in (exchange.RESULT_STDOUT, exchange.RESULT_STDERR):
            source = root / name
            if _regular(root, source):
                (partial / name).write_bytes(_tail(source, exchange.RESULT_LIMITS[name])[1])
    if admitted is not None:
        try:
            _bundle(root / "repo", admitted, partial / exchange.RESULT_BUNDLE)
        except (OSError, ValueError, subprocess.CalledProcessError):
            (partial / exchange.RESULT_BUNDLE).unlink(missing_ok=True)
            stderr = partial / exchange.RESULT_STDERR
            with stderr.open("ab") as errors:
                errors.write(b"could not package the worker result commits\n")
            error_tail = _tail(stderr, exchange.RESULT_LIMITS[exchange.RESULT_STDERR])[1]
            stderr.write_bytes(error_tail)
            code = 1
    artifacts = {}
    for name in exchange.RESULT_LIMITS:
        if name == exchange.RESULT_MANIFEST:
            continue
        artifact = partial / name
        if artifact.is_file():
            with artifact.open("rb") as source:
                artifacts[name] = {"size": artifact.stat().st_size, "sha256": hashlib.file_digest(source, "sha256").hexdigest()}
    metadata = {"exit": code, "stopped": stopped, "session": session, "hit": hit, "ended": datetime.now(UTC).isoformat(), "artifacts": artifacts}
    (partial / exchange.RESULT_MANIFEST).write_text(json.dumps(metadata), encoding="utf-8")
    partial.rename(root / RESULT)


def seal_failure(root: Path, reason: str) -> None:
    _seal(root, code=1, failure=reason)


def _watch(root: Path, owned: _lifetime.OwnedProcess, out: _Stream, err: _Stream, progress: IO[bytes]) -> tuple[int | None, bool]:
    next_beat = time.monotonic()
    counter = 0
    while (code := owned.poll()) is None and not (root / STOP).exists():
        now = time.monotonic()
        if now >= next_beat:
            try:
                atomic_write_bytes(root / HEARTBEAT, f"{counter + 1}\n".encode("ascii"))
            except AtomicWriteError as error:
                # A simultaneous state read can briefly block replacement on Windows.
                if sys.platform != "win32" or not error.replacing or not isinstance(error.failure, PermissionError):
                    raise
                next_beat = now + POLL_SECONDS
            else:
                counter += 1
                next_beat = now + _BEAT_SECONDS
        copied_output = out.copy(progress)
        copied_error = err.copy(progress)
        if not copied_output and not copied_error:
            time.sleep(POLL_SECONDS)
    return code, (root / STOP).exists()


def _run(home: Path, root: Path, agent: Agent) -> None:
    atomic_write_bytes(root / SUPERVISOR, json.dumps([os.getpid(), psutil.Process().create_time()]).encode("ascii"))
    if (root / STOP).exists():
        _seal(root, code=None, stopped=True)
        return
    try:
        brief_path = root / exchange.INPUT_BRIEF
        repo = root / "repo"
        if not _regular(root, brief_path) or not _home.owner_path_safe(repo, root) or not repo.is_dir():
            raise ValueError("worker inputs are missing or linked")
        data = _read(root, exchange.INPUT_LAUNCH, _LIMIT + 1)
        if len(data) > _LIMIT:
            raise ValueError("worker launch exceeds the exchange limit")
        launch = _Launch.model_validate_json(data)
        if any("\0" in argument for argument in launch.args):
            raise ValueError("invalid launch argument")
        admitted = _read(root, STAGED, 65).decode("ascii").strip()
        tool = _accounts.get_tool(agent.tool)
        program, prefix = _launchers.command_prefix(_launchers.target(agent, tool, home))
        command = _native_command(str(program), [*prefix, *launch.args])
    except (OSError, ValueError, _accounts.AccountError, _launchers.LauncherError):
        seal_failure(root, "could not prepare the worker member")
        return
    env = environment(home) | {
        "TZ": "UTC",
        "LEGION_ROLE": "member",
        "LEGION_TASK": str(brief_path),
        "LEGION_PRIVATE_CHECKOUT": "1",
        tool.config_env: str(_home.resolve_directory(_home.home_path(agent.config_dir, home))),
    }
    inbox = root / INBOX
    if inbox.is_dir() and _home.owner_path_safe(inbox, root):
        env["LEGION_INBOX"] = str(inbox)
    session: str | None = None
    hit: Hit | None = None

    def on_hit(value: Hit) -> None:
        nonlocal hit
        if value.terminal:
            hit = value

    claude = ClaudeStream(on_hit) if tool.id == "claude" else None

    def read_line(line: bytes, *, stderr: bool = False) -> None:
        nonlocal hit, session
        text = line.decode("utf-8", errors="replace")
        session = session or reported_session_id(text)
        if claude is not None and not stderr:
            claude.read((line,))
        if tool.id == "codex" and stderr and text.strip():
            # A Codex quota line counts only if it is the final nonempty line on stderr.
            hit = stderr_hit(tool.id, text, datetime.now(UTC), UTC)

    with (
        (brief_path if launch.stdin else Path(os.devnull)).open("rb") as brief,
        (root / exchange.RESULT_STDOUT).open("xb", buffering=0) as output,
        (root / exchange.RESULT_STDERR).open("xb", buffering=0) as errors,
        (root / exchange.RESULT_STDOUT).open("rb", buffering=0) as stdout,
        (root / exchange.RESULT_STDERR).open("rb", buffering=0) as stderr,
        (root / PROGRESS).open("xb", buffering=0) as progress,
        _lifetime.own(command, cwd=repo, env=env, stdin=brief, stdout=output, stderr=errors) as owned,
    ):
        out = _Stream(stdout, read_line)
        err = _Stream(stderr, lambda line: read_line(line, stderr=True))
        code, stopped = _watch(root, owned, out, err, progress)
        if not _lifetime.end_and_confirm(owned):
            (root / _UNKNOWN).write_text("worker writer shutdown could not be confirmed\n", encoding="utf-8")
            return
        out.copy(progress, final=True)
        err.copy(progress, final=True)
    if claude is not None and claude.session_id and valid_session_id(claude.session_id):
        session = claude.session_id
    reset = (hit.reset_at.isoformat() if hit.reset_at else "unknown") if hit else None
    eligible = launch.mode == "build" and code == 0 and not stopped and hit is None
    _seal(root, code=code, stopped=stopped, session=session, hit=reset, admitted=admitted if eligible else None)


def supervise(home: Path, root: Path, agent: Agent) -> None:
    try:
        _run(home, root, agent)
    except (OSError, ValueError, psutil.Error):
        with suppress(OSError):
            atomic_write_bytes(root / _UNKNOWN, b"worker supervision did not complete\n")
