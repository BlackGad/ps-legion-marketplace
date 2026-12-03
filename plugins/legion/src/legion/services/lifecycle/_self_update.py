# The worker keeps the requesting Legion runtime available through shutdown, update and resume.

import json
import math
import mmap
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import uuid
from collections.abc import Callable, Sequence
from contextlib import redirect_stderr, suppress
from datetime import datetime
from pathlib import Path

import click
import psutil
from filelock import FileLock, Timeout

from legion.core import (
    _home,
    _process,
    _run,
    _settings_io,
    _stop_event,
)
from legion.core._apply import Plan, Step, apply
from legion.core._atomic_write import AtomicWriteError, atomic_write_bytes
from legion.services.channels import _channel, _overseer
from legion.services.channels._overseer import HANDOFF, RESULT
from legion.services.installation import _uv_tool
from legion.services.lifecycle import _lifecycle, _plugins
from legion.services.repository import _lease, _repository

WORKER_ERROR = Path(".legion/temp/self-update.err")
START_FAILURE = "Legion self-update failed before stopping the overseer. Read the saved handoff and check the update log."
ERRORS = (*_lifecycle.ERRORS, _channel.ChannelError, _overseer.OverseerError, _repository.RepositoryError, _lease.LeaseError, psutil.Error, ValueError)
SW_SHOWMINNOACTIVE = 7  # Windows: show minimized, keep the active window
COMMAND_SECONDS = 180.0
PREVIEW_SECONDS = 90.0
LEASE_SECONDS = 90.0
TELEGRAM_SECONDS = 30.0

# Log import failures before the worker can open its error log.
_WORKER_BOOTSTRAP = """
import runpy
import sys
import traceback

error_log = sys.argv.pop(1)
module = sys.argv.pop(1)
try:
    runpy.run_module(module, run_name="__main__", alter_sys=True)
except Exception:
    with open(error_log, "a", encoding="utf-8") as errors:
        traceback.print_exc(file=errors)
    raise SystemExit(1)
"""

# Windows Terminal can dispatch a tab from an existing process with a different environment.
_TERMINAL_BOOTSTRAP = """
import json
import mmap
import subprocess
import sys

error_log, tag, size = sys.argv[1:]
try:
    with mmap.mmap(-1, int(size), tagname=tag, access=mmap.ACCESS_READ) as transfer:
        payload = json.loads(transfer.read())
    if not isinstance(payload, list) or len(payload) != 3:
        raise ValueError
    command, repo, environment = payload
    if not (isinstance(command, list) and command and all(isinstance(arg, str) for arg in command)
            and isinstance(repo, str) and isinstance(environment, dict)
            and all(isinstance(value, str) for value in environment.values())):
        raise ValueError
except (OSError, ValueError):
    try:
        with open(error_log, "a", encoding="utf-8") as errors:
            errors.write("Could not read the self-update terminal payload.\\n")
    except OSError:
        pass
    raise SystemExit(1)
raise SystemExit(subprocess.call(command, cwd=repo, env=environment))
"""


class OtherSessionsError(ValueError):
    pass


class RelaunchError(Exception):
    pass


# Keep the tool name and its operation; the executable's folder would dominate the line.
def _short(words: Sequence[str]) -> str:
    return f"{Path(words[0]).stem} {' '.join(words[1:])}"


def _timeout(default: float) -> float:
    try:
        seconds = float(os.environ.get("LEGION_SELF_UPDATE_TIMEOUT", default))
    except ValueError:
        return default
    return seconds if math.isfinite(seconds) and seconds > 0 else default


def _source(source: str) -> str:
    if Path(source).is_dir():
        return str(_home.resolve_directory(Path(source)))
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", source):
        raise ValueError("Choose a local checkout or a GitHub owner/repository for self-update")
    return source


def _require_launcher(home: Path, launch_id: str) -> psutil.Process:
    if process := _stop_event.launch_process(home, launch_id):
        return process
    raise ValueError("Self-update requires the overseer session to be running under its Legion launcher")


def _check_other_sessions(home: Path, pid: int) -> None:
    others = []
    for process_id in _stop_event.running(home):
        if process_id == pid:
            continue
        if pid in {process.pid for process in _process.ancestors(process_id)}:
            # The plugin starts its MCP server with the single argument "mcp".
            # A member launched from the overseer's tree still has its own launcher.
            try:
                command = psutil.Process(process_id).cmdline()
            except psutil.NoSuchProcess:
                continue
            except psutil.AccessDenied:
                command = []
            if command[1:] == ["mcp"] or command[-3:] == ["-m", "legion.cli", "mcp"]:
                continue
            if len(command) == 3 and Path(command[1]).stem == "legion" and command[2] == "mcp":
                continue
        others.append(str(process_id))
    if others:
        raise OtherSessionsError(f"Cannot self-update while other Legion sessions are running (process {', '.join(others)}). Close them first.")


def request(home: Path, source: str, ref: str, session_id: str | None, *, source_explicit: bool) -> int:
    repo = _repository.code_root(Path.cwd())
    caller = _process.process_info(os.getpid())
    if caller is None:
        raise ValueError("Could not verify the requesting self-update command")
    with _lease.guard(repo):
        current = _lease.require_holder(repo)
        _overseer.prepare_resume(repo, home, current, session_id)
        owner = _require_launcher(home, current.launch_id)
    if not _home.owner_path_safe(repo / HANDOFF, repo) or not (repo / HANDOFF).is_file():
        raise ValueError("Save the overseer handoff before self-update")
    lock = _home.run_folder(home) / "self-update.lock"
    error_log = home / WORKER_ERROR
    if not (_home.owner_path_safe(repo / RESULT, repo) and _home.owner_path_safe(lock, home) and _home.owner_path_safe(error_log, home)):
        raise ValueError("The self-update log or lock path contains a link")
    try:
        with FileLock(lock, timeout=0):
            pass
    except Timeout:
        raise ValueError("A Legion self-update is already running in this home") from None
    source = _source(source)
    uv = _uv_tool.find_uv()
    if uv is None:
        raise ValueError(_uv_tool.UV_MISSING)
    click.echo("Checking installed tools for changes...")

    def checked(words: Sequence[str], result: _run.RunResult | None) -> None:
        if result is not None and not result.timed_out:
            click.echo(f"checked: {_short(words)}")

    try:
        with _lifecycle.saved_path(), _run.bound_commands(_timeout(COMMAND_SECONDS), checked, _timeout(PREVIEW_SECONDS)):
            preview = _lifecycle.plan(home, "update", source=source, source_explicit=source_explicit, ref=ref, dry_run=True, self_update=True)
            installed = _uv_tool.running_from_tool(uv) if preview.steps else False
    except _run.CommandTimeoutError:
        raise ValueError("Legion self-update timed out while checking for changes. The overseer is still running.") from None
    if not preview.steps:
        click.echo("skip: self-update (already current)")
        return 0
    _check_other_sessions(home, owner.pid)

    arguments = [str(home), str(repo), source, str(int(source_explicit)), ref, str(caller.pid), caller.started_at.isoformat(), session_id or ""]
    try:
        _start_worker(home, repo, error_log, arguments, installed=installed)
    except (OSError, ValueError, subprocess.SubprocessError):
        _write_result(repo, START_FAILURE)
        raise ValueError(f"{START_FAILURE} Result: {repo / RESULT}") from None
    click.echo(f"Legion self-update queued. This session will stop and reopen. Result: {repo / RESULT}")
    return 0


def _start_worker(home: Path, repo: Path, error_log: Path, arguments: list[str], *, installed: bool) -> None:
    environment = _run.launch_environment() | {"LEGION_HOME": str(home)}
    error_log.parent.mkdir(parents=True, exist_ok=True)
    # Reserve path space for Windows native extensions inside the copied runtime.
    scratch = Path(tempfile.mkdtemp(prefix="su-", dir=error_log.parent))
    ready = scratch / "ready"
    python = Path(sys.executable)
    try:
        if installed:
            runtime = scratch / "py"
            shutil.copytree(sys.prefix, runtime, symlinks=sys.platform != "win32")
            python = runtime / python.relative_to(sys.prefix)
        command = _run.supervise_runtime(scratch / "worker.runtime", [str(python), "-c", _WORKER_BOOTSTRAP, str(error_log), __name__, str(ready), *arguments])
        if _start_terminal_worker(repo, error_log, command, environment, ready):
            return
        if sys.platform == "win32":
            # The console opens minimized on the taskbar without taking focus.
            window = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=SW_SHOWMINNOACTIVE)
            process = subprocess.Popen(command, cwd=repo, env=environment, startupinfo=window, creationflags=subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_BREAKAWAY_FROM_JOB)
        else:
            with error_log.open("ab") as errors:
                process = subprocess.Popen(command, cwd=repo, env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True)
        _wait_for_worker(process, ready)
    except (OSError, ValueError, subprocess.SubprocessError):
        shutil.rmtree(scratch, ignore_errors=True)
        raise


def _start_terminal_worker(repo: Path, error_log: Path, command: list[str], environment: dict[str, str], ready: Path) -> bool:
    if sys.platform != "win32":
        return False
    # Keep the bootstrap runnable after scratch cleanup and avoid embedded double quotes in wt's argv.
    bootstrap = f"exec(bytes.fromhex('{_TERMINAL_BOOTSTRAP.encode().hex()}'))"
    tab = [str(repo), command[0], "-I", "-c", bootstrap, str(error_log)]
    if not _run.terminal_accepts(tab) or not (terminal := shutil.which("wt", path=environment.get("PATH"))):
        return False
    # Keep the environment in shared memory until the worker acknowledges startup.
    payload = json.dumps([command, str(repo), environment]).encode()
    tag = f"LegionSelfUpdate-{uuid.uuid4().hex}"
    with mmap.mmap(-1, len(payload), tagname=tag) as transfer:
        transfer.write(payload)
        try:
            process = subprocess.Popen([terminal, "-w", "0", "new-tab", "-d", *tab, tag, str(len(payload))], cwd=repo, env=environment, creationflags=subprocess.CREATE_BREAKAWAY_FROM_JOB)
        except OSError:
            return False
        return _wait_for_worker(process, ready, terminal=True)


def _wait_for_worker(process: subprocess.Popen[bytes], ready: Path, *, terminal: bool = False) -> bool:
    deadline = time.monotonic() + _stop_event.WAIT_SECONDS
    while not ready.exists():
        code = process.poll()
        if terminal and code not in (None, 0):
            return False
        # A successful wt handoff can exit before the worker starts in the tab.
        if (not terminal and code is not None) or time.monotonic() >= deadline:
            raise TimeoutError("The self-update worker did not start")
        time.sleep(0.05)
    # A separate acknowledgment works even if the worker still has ready open.
    ready.with_suffix(".ack").touch()
    return True


def _write_result(repo: Path, line: str, details: str = "") -> None:
    if not _home.owner_path_safe(repo / RESULT, repo):
        raise ValueError("The self-update log path contains a link")
    for attempt in range(5):
        try:
            atomic_write_bytes(repo / RESULT, f"{line}\n{details}".encode(), keep_mode=False)
            return
        except AtomicWriteError as error:
            # A reader following the result can briefly deny replacement on Windows.
            if sys.platform != "win32" or not isinstance(error.failure, PermissionError) or attempt == 4:
                raise
            time.sleep(0.025)


def _report_failure(home: Path, repo: Path, channels: list[str], guardian: str, line: str, details: str = "") -> None:
    with suppress(OSError, ValueError):
        _write_result(repo, line, details)
    sent = failed = 0
    try:
        settings = _settings_io.load(home)
    except _settings_io.SettingsError:
        failed = 1
    else:
        for channel in settings.channels:
            if channel.id in channels and channel.guardian == guardian and channel.kind == "telegram":
                try:
                    with _run.bound_commands(_timeout(TELEGRAM_SECONDS)):
                        result = _run.run_command(sys.executable, ["-m", "legion.cli", "--home", str(home), "telegram", "send", "--channel", channel.id, "--chat", channel.target, "--text", line])
                except (OSError, ValueError, _run.CommandTimeoutError):
                    failed += 1
                else:
                    sent += result.exit_code == 0
                    failed += result.exit_code != 0
    outcomes = []
    if sent:
        outcomes.append(f"Telegram fallback sent ({sent}).")
    if failed:
        outcomes.append(f"Telegram fallback failed ({failed}).")
    if not outcomes:
        outcomes.append("No Telegram fallback destination configured.")
    with suppress(OSError, ValueError):
        _write_result(repo, " ".join([line, *outcomes]), details)


def _log_error(error: Exception) -> None:
    # The traceback locates the failure without recording arbitrary exception details.
    with suppress(OSError):
        traceback.print_tb(error.__traceback__)
        print(type(error).__name__, file=sys.stderr, flush=True)


def _update(home: Path, repo: Path, owner: psutil.Process, changes: Plan) -> tuple[bool, str, str]:
    # Preparation and plugin changes happen after the old launcher has released its files.
    stage = "waiting for registered sessions to exit"
    command = ""
    result: _run.RunResult | None = None

    def record(step: Step) -> None:
        nonlocal stage, command, result
        stage = f"updating {step.target}"
        command, result = "", None
        _write_result(repo, f"Legion self-update is {stage}.")

    def report(words: Sequence[str], outcome: _run.RunResult | None) -> None:
        nonlocal command, result
        command, result = _run.display_command(words), outcome

    def report_failure(error: Exception) -> None:
        nonlocal command, result
        # A listing can fail while building the plan and be reported by its step later.
        if isinstance(error, _plugins.PluginCommandError):
            command, result = error.command, error.result

    def failure(reason: str = "") -> tuple[bool, str, str]:
        line = f"Legion self-update failed while {stage}"
        if not command:
            return False, f"{line}. {reason}".rstrip(), ""
        status = f"exit code {result.exit_code}" if result is not None else "could not start"
        if result is not None and result.timed_out:
            status = f"timed out, {status}"
        details = []
        if result is not None:
            if result.exit_code == 0 and reason:
                details.append(reason)
            details.extend([*result.output.splitlines(), *result.error.splitlines()][-5:])
        return False, f"{line}. {command} ({status}).", "".join(f"{detail}\n" for detail in details)

    try:
        _uv_tool.stop_running(home)
        if _stop_event.still_running(owner):
            return False, "Legion self-update failed because the repository still has a live overseer.", ""
        with _run.bound_commands(_timeout(COMMAND_SECONDS), report):
            applied = apply(changes, yes=True, say=lambda _line: None, errors=_lifecycle.ERRORS, on_step=record, on_failure=report_failure)
        if applied.failures:
            return failure(applied.failures[0][1])
        return True, "Legion update applied.", ""
    except _run.CommandTimeoutError:
        return failure("A command timed out.")
    except Exception as error:
        _log_error(error)
        return failure()
    finally:
        _stop_event.clear_stop(home)


def _wait_for_request(requester: int, started: datetime) -> None:
    deadline = time.monotonic() + _stop_event.WAIT_SECONDS
    while (process := _process.process_info(requester)) is not None and _process.same_start_time(process.started_at, started):
        if time.monotonic() >= deadline:
            raise TimeoutError("requester timeout")
        time.sleep(0.1)


def _worker(home: Path, repo: Path, source: str, ref: str, requester: int, started: datetime, session_id: str | None, ready: Path, *, source_explicit: bool) -> int:
    lock = FileLock(_home.run_folder(home) / "self-update.lock", timeout=0)
    try:
        lock.acquire()
    except Timeout:
        return 0
    try:
        saved = None
        try:
            with _lease.guard(repo):
                lease = _lease.require_holder(repo)
                saved = _overseer.prepare_resume(repo, home, lease, session_id)
                owner = _require_launcher(home, lease.launch_id)
            pid = owner.pid
            _write_result(repo, "Legion self-update is waiting for the requesting command to exit.")
            _wait_for_request(requester, started)
            if not ready.with_suffix(".ack").exists():
                raise TimeoutError("The requesting command did not acknowledge the worker")
            _check_other_sessions(home, pid)
            with _lifecycle.saved_path(), _run.bound_commands(_timeout(COMMAND_SECONDS)):
                _write_result(repo, "Legion self-update is checking for changes.")
                changes = _lifecycle.plan(home, "update", source=source, source_explicit=source_explicit, ref=ref, self_update=True)
                if not changes.steps:
                    _write_result(repo, "Legion self-update skipped. Legion is already current.")
                    return 0
                with _lease.guard(repo):
                    if _lease.require_holder(repo) != lease or _require_launcher(home, lease.launch_id) != owner:
                        raise ValueError("The overseer launch changed before self-update")
                    _write_result(repo, "Legion self-update is stopping registered sessions.")
                    updated, line, details = _update(home, repo, owner, changes)
        except Exception as error:
            _log_error(error)
            line = START_FAILURE
            if isinstance(error, OtherSessionsError):
                line = str(error)
            if saved is not None:
                _report_failure(home, repo, saved.channels, saved.guardian, line)
            else:
                with suppress(OSError, ValueError):
                    _write_result(repo, line)
            return 1
        try:
            owner_running = _stop_event.still_running(owner)
        except Exception as error:
            _log_error(error)
            owner_running = psutil.pid_exists(pid)
        if owner_running:
            _report_failure(home, repo, saved.channels, saved.guardian, f"{line} The overseer is still running.", details)
            return 1
        try:
            _overseer.save_last(repo, home, saved)
            _write_result(repo, line, f"Waiting for the replacement overseer to take the lease.\n{details}")
        except Exception as error:
            _log_error(error)
            _report_failure(
                home, repo, saved.channels, saved.guardian, f"{line} Overseer relaunch could not save the launch or update result. Open Legion in this repository and read the saved handoff.", details
            )
            return 1
    finally:
        lock.release()

    return _resume(home, repo, saved, updated, line, lease.tool, details, ready.parent)


def _resume(home: Path, repo: Path, saved: _overseer.LastLaunch, updated: bool, line: str, tool: str, details: str, runtime: Path) -> int:
    observed = False

    def observe(launch_id: str, poll: Callable[[], int | None]) -> None:
        nonlocal observed
        deadline = time.monotonic() + _timeout(LEASE_SECONDS)
        while time.monotonic() < deadline:
            lease = _lease.state(repo).lease
            if lease and lease.launch_id == launch_id and (lease.tool, lease.account) == (tool, saved.account):
                observed = True
                outcome = "Legion self-update completed." if updated else line
                try:
                    if (repo / RESULT).read_text(encoding="utf-8").partition("\n")[0] == line:
                        _write_result(repo, f"{outcome} Overseer replacement lease observed.", details)
                except (OSError, ValueError) as error:
                    _log_error(error)
                return
            if (code := poll()) is not None:
                raise RelaunchError(f"exited with code {code} before taking the replacement lease")
            time.sleep(0.05)
        raise RelaunchError("timed out waiting for the replacement lease")

    try:
        # After a failed update the worker's runtime can still reopen the session.
        launcher = [_updated_command()] if updated else [sys.executable, "-m", "legion.cli"]
        _overseer.relaunch(repo, saved.launch_id, line, launcher, observe, runtime)
    except Exception as error:
        _log_error(error)
        if not observed:
            reason = str(error) if isinstance(error, RelaunchError) else "could not start"
            failure = f"{line} Overseer relaunch {reason}. Open Legion in this repository and read the saved handoff."
            _report_failure(home, repo, saved.channels, saved.guardian, failure, details)
            return 1
    return int(not updated)


def _updated_command() -> str:
    with _lifecycle.saved_path(), _run.bound_commands(_timeout(COMMAND_SECONDS)), suppress(OSError, _run.CommandTimeoutError):
        uv = _uv_tool.find_uv()
        folder = _uv_tool.bin_directory(uv) if uv else None
        if folder is not None and folder.is_absolute() and (command := shutil.which(str(folder / _uv_tool.TOOL))):
            return command
    raise RelaunchError("could not find the updated Legion command in uv's tool bin directory")


if __name__ == "__main__":
    ready, home, repo, source, explicit, ref, requester, started, session = sys.argv[1:]
    with (Path(home) / WORKER_ERROR).open("a", encoding="utf-8") as errors, redirect_stderr(errors):
        try:
            Path(ready).touch()
            code = _worker(Path(home), Path(repo), source, ref, int(requester), datetime.fromisoformat(started), session or None, Path(ready), source_explicit=explicit == "1")
        except Exception as error:
            _log_error(error)
            with suppress(OSError, ValueError):
                _write_result(Path(repo), START_FAILURE)
            code = 1
    raise SystemExit(code)
