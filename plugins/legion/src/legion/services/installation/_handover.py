# Run the detached work with base Python so uv can replace Legion's environment.

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, TextIO, TypedDict

# Base Python runs this file as a script without Legion installed.
if __name__ == "__main__":
    _process = None
    _HELPER_CREATION_FLAGS = 0
else:
    from legion.core import _process
    from legion.core._run import hidden_creation_flags

    _HELPER_CREATION_FLAGS = hidden_creation_flags()

if sys.platform == "win32":
    import _winapi

UV_WAIT_SECONDS = 60
WINDOWS_DELETE_ATTEMPTS = 30
FAILURE_PREFIX = "legion handover failed:"
UPDATE_FAILURE_PREFIX = "Legion could not finish updating."
INSTALL_FAILURE_PREFIX = "Legion could not finish installing."
REMOVAL_FAILURE_PREFIX = "legion removal failed:"
UPDATE_COMPLETE = "Legion updated."
INSTALL_COMPLETE = "Legion installed."
UPDATE_INSTALL_SECONDS = 180
SAVED_TOOL_FOLDER = "legion-previous"
MOVE_REFUSED = "Could not move Legion's files"
CLOSE_FILES = "Close open Legion sessions and any Claude, Codex or Copilot windows using Legion."
_PRIVATE_LOCATION = re.compile(r"""(?i)(?:\b[a-z][a-z0-9+.-]*://|(?<![\w.])(?:[a-z]:[\\/]|\\\\|/)).*?(?=[`"]|: |$)""")
_CREDENTIAL = re.compile(r"(?i)\b(?:(?:token|password|api[_-]?key|authorization)\s*[:=]|bearer\s+).*")


class LauncherStartError(Exception):
    pass


class MoveRefusedError(OSError):
    def __init__(self) -> None:
        super().__init__(f"{MOVE_REFUSED}. {CLOSE_FILES}")


class RollbackError(OSError):
    pass


@dataclass(frozen=True)
class InstallOutcome:
    code: int
    reason: str = ""
    rollback_failed: bool = False
    launcher_works: bool | None = None
    receipt_failed: bool = False


class ServiceRegistration(TypedDict):
    command: list[str]
    unavailable_code: int
    skip: str
    warning: str
    timeout: int


def start(
    command: list[str],
    cleanup: list[Path],
    *,
    purge: list[Path],
    log: Path | None,
    receipt: tuple[Path, str | None] | None = None,
    update_version: str | None = None,
    register: Optional[ServiceRegistration] = None,
    replacement: tuple[Path, Path] | None = None,
    recovery: str | None = None,
) -> None:
    if not (command or purge):
        return
    python = getattr(sys, "_base_executable", sys.executable)
    code = Path(__file__).read_text(encoding="utf-8")
    if log is not None:
        try:
            log.parent.mkdir(parents=True, exist_ok=True)
            log.write_bytes(b"")
        except OSError:
            if command:
                raise
            log = None
    flags = _HELPER_CREATION_FLAGS
    args = json.dumps(
        [
            _parent_pids(),
            UV_WAIT_SECONDS,
            list(map(str, cleanup)),
            list(map(str, purge)),
            command,
            str(log) if log else None,
            (str(receipt[0]), receipt[1]) if receipt else None,
            flags,
            update_version,
            register,
            list(map(str, replacement)) if replacement else None,
            recovery,
        ]
    )
    program = [python, "-I", "-c", code, args]
    if sys.platform == "win32":
        subprocess.Popen(program, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NEW_PROCESS_GROUP | flags)
    else:
        subprocess.Popen(program, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def _parent_pids() -> list[int]:
    pid = os.getpid()
    if sys.platform == "win32" and _process is not None:
        # uv's launcher can still have legion.exe open after its Python exits.
        for parent in _process.ancestors(pid):
            name = parent.name.lower()
            if name == "legion.exe":
                return [pid, parent.pid]
            if not name.startswith("python"):
                break
    return [pid]


def _wait_for_exit(pid: int, deadline: float) -> None:
    if sys.platform == "win32":
        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, pid)
        except OSError as error:
            if error.winerror == 87:  # The process has already exited.
                return
            raise
        try:
            remaining = max(0.0, deadline - time.monotonic())
            if _winapi.WaitForSingleObject(handle, int(remaining * 1000)) == _winapi.WAIT_OBJECT_0:
                return
        finally:
            _winapi.CloseHandle(handle)
    else:
        while True:
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                return
            if time.monotonic() >= deadline:
                break
            time.sleep(0.2)
    raise TimeoutError("Timed out waiting for the legion command to exit")


def _remove(path: Path) -> None:
    if path.is_symlink():
        path.unlink(missing_ok=True)
    elif path.is_junction():
        path.rmdir()
    elif path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _saved_folder(path: Path) -> Path:
    # uv parses the outer directory as a package name. Keep its receipt below that directory.
    return path.parent / SAVED_TOOL_FOLDER / "saved"


def has_saved_files(tool: Path, launcher: Path) -> bool:
    return any(_saved_folder(path).is_dir() for path in (tool, launcher))


def _save(path: Path) -> Path:
    folder = _saved_folder(path)
    if any(part.is_symlink() or part.is_junction() for part in (folder.parent, folder)):
        raise MoveRefusedError()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        saved = folder / path.name
        if os.path.lexists(saved):
            # An interrupted attempt can still hold the working copy. Save each later attempt alongside it.
            suffixes = (item.suffix.removeprefix(".") for item in folder.glob(f"{path.name}.*"))
            number = max((int(suffix) for suffix in suffixes if suffix.isascii() and suffix.isdecimal()), default=0) + 1
            saved = folder / f"{path.name}.{number}"
        return path.rename(saved)
    except OSError:
        _remove_empty_save_folders(folder)
        raise MoveRefusedError() from None


def _remove_empty_save_folders(folder: Path) -> None:
    for directory in (folder, folder.parent):
        with suppress(OSError):
            directory.rmdir()


def replace_tool(tool: Path, launcher: Path, install: Callable[[], int], *, updating: bool = False, progress: Callable[[str], None] | None = None, flags: int = 0) -> int:
    # A plain install leaves a launcher with no uv tool alone. uv decides whether it owns that file.
    paths = (launcher, tool) if updating or os.path.lexists(tool) or not os.path.lexists(launcher) else (tool,)
    with ExitStack() as rollback:
        missing: list[Path] = []
        for path in paths:
            if os.path.lexists(path):
                rollback.callback(_restore, _save(path), path)
            else:
                missing.append(path)
        for path in missing:
            rollback.callback(_restore, None, path)
        result = install()
        if result == 0:
            if not command_works(launcher, flags):
                raise LauncherStartError("The new Legion version does not start")
            rollback.pop_all()
            _remove_saved_files(tool, launcher, progress)
        return result


def clean_saved_files(tool: Path, launcher: Path, flags: int, progress: Callable[[str], None] | None) -> None:
    if has_saved_files(tool, launcher) and command_works(launcher, flags):
        _remove_saved_files(tool, launcher, progress)


def _remove_saved_files(tool: Path, launcher: Path, progress: Callable[[str], None] | None) -> None:
    for folder in dict.fromkeys(_saved_folder(path) for path in (tool, launcher)):
        try:
            if folder.parent.is_symlink() or folder.parent.is_junction():
                continue
            _remove(folder)
            _remove_empty_save_folders(folder)
        except OSError:
            if progress:
                progress("The previous Legion files are still saved. The next update will try to remove them.")


def _restore(saved: Path | None, path: Path) -> None:
    if saved is not None and not os.path.lexists(saved):
        return
    try:
        purge_folder(path)
        if saved is not None:
            saved.rename(path)
            _remove_empty_save_folders(saved.parent)
    except OSError as error:
        raise RollbackError(f"Could not restore Legion's saved files: {error.strerror or type(error).__name__}") from error


def command_works(launcher: Path, flags: int) -> bool:
    try:
        return (
            subprocess.run([str(launcher), "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, creationflags=flags, timeout=60).returncode == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def purge_folder(path: Path) -> None:
    if path.parent.is_symlink() or path.parent.is_junction():
        raise OSError(f"Parent folder is a link: {path.parent}")
    attempts = WINDOWS_DELETE_ATTEMPTS if sys.platform == "win32" else 1
    for attempt in range(attempts):
        try:
            _remove(path)
            return
        except OSError as error:
            if isinstance(error, FileNotFoundError) and not os.path.lexists(path):
                return
            if attempt == attempts - 1:
                raise
            time.sleep(1)


def hide_private_details(text: str) -> str:
    return _CREDENTIAL.sub("[credential hidden]", _PRIVATE_LOCATION.sub("[path hidden]", " ".join(text.split())))


def uv_reason(output: str, code: int, *, timed_out: bool = False) -> str:
    timeout = "Installation timed out" if timed_out else ""
    text = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)
    lines = text.splitlines()
    for index, raw in enumerate(lines):
        line = raw.strip()
        if line.startswith(("error:", "×")):
            lines = [line.removeprefix("error:").removeprefix("×"), *lines[index + 1 :]]
            diagnostic = "uv reported: " + hide_private_details(" ".join(part.strip(" ╰─▶├│") for part in lines)[:4000])
            return ". ".join(part for part in (timeout, diagnostic) if part)[:500]
    return timeout or f"uv tool install exited {code}"


def install_error(error: Exception, reason: str = "") -> InstallOutcome:
    message = error.strerror if isinstance(error, OSError) else None
    detail = MOVE_REFUSED if isinstance(error, MoveRefusedError) else reason or hide_private_details(message or str(error))
    return InstallOutcome(1, detail, rollback_failed=isinstance(error, RollbackError))


def _run(pids: list[int], timeout: float, command: list[str], stream: TextIO, flags: int, update_version: str | None, failure_prefix: str, replacement: tuple[Path, Path] | None) -> InstallOutcome:
    outcome = InstallOutcome(0)

    def say(message: str) -> None:
        print(message, file=stream, flush=True)

    def install() -> int:
        nonlocal outcome
        if not (update_version or replacement):
            return subprocess.run(command, stdout=stream, stderr=stream, check=False, creationflags=flags).returncode
        with tempfile.TemporaryFile() as output:
            timed_out = False
            install_timeout = UPDATE_INSTALL_SECONDS if update_version else None
            try:
                code = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=False, creationflags=flags, timeout=install_timeout).returncode
            except subprocess.TimeoutExpired:
                code, timed_out = 1, True
            if code:
                output.seek(0)
                outcome = InstallOutcome(code, uv_reason(output.read().decode("utf-8", errors="replace"), code, timed_out=timed_out))
            return code

    try:
        if update_version:
            say("Waiting for the Legion command to exit...")
        deadline = time.monotonic() + timeout
        for pid in pids:
            _wait_for_exit(pid, deadline)
        if not command:
            say("purging legion folders")
            return outcome
        if update_version:
            say(f"Installing Legion {update_version}...")
        code = replace_tool(*replacement, install, updating=bool(update_version), progress=say, flags=flags) if replacement else install()
        if update_version or replacement:
            return outcome if code else InstallOutcome(0, launcher_works=True if replacement else None)
        message = f"uv tool command exited {code}"
        say(f"\n{failure_prefix} {message}" if code else f"\n{message}")
        return InstallOutcome(code)
    except LauncherStartError as error:
        return install_error(error)
    except OSError as error:
        if update_version or replacement:
            return install_error(error, outcome.reason)
        say(f"{failure_prefix} {error}")
        return InstallOutcome(1)


def record_source(path: Path, content: str | None) -> InstallOutcome:
    try:
        if content is None:
            path.unlink(missing_ok=True)
        else:
            path.write_text(content, encoding="utf-8")
    except OSError as error:
        reason = f"Could not record the installed source: {error.strerror or type(error).__name__}"
        return InstallOutcome(1, hide_private_details(reason), launcher_works=True, receipt_failed=True)
    return InstallOutcome(0, launcher_works=True)


def remove_temporary(path: Path, progress: Callable[[str], None]) -> None:
    try:
        _remove(path)
    except OSError as error:
        reason = hide_private_details(error.strerror or type(error).__name__)
        progress(f"Some temporary Legion files could not be removed ({reason}).")


def _finish_install(outcome: InstallOutcome, receipt: tuple[str, str | None] | None, cleanup: list[str], stream: TextIO) -> InstallOutcome:
    if not outcome.code and receipt:
        path, content = receipt
        outcome = record_source(Path(path), content)
    for path in map(Path, cleanup):
        remove_temporary(path, lambda line: print(line, file=stream))
    return outcome


def main() -> int:
    pids, timeout, cleanup, purge, command, log, receipt, flags, update_version, register, paths, recovery = json.loads(sys.argv[1])
    replacement = (Path(paths[0]), Path(paths[1])) if paths else None
    removing = command[1:3] == ["tool", "uninstall"] or (not command and bool(purge))
    failure_prefix = REMOVAL_FAILURE_PREFIX if removing else FAILURE_PREFIX
    with ExitStack() as files:
        try:
            stream = files.enter_context(open(log or os.devnull, "a", encoding="utf-8"))
        except OSError:
            stream = files.enter_context(open(os.devnull, "a", encoding="utf-8"))
        outcome = _run(pids, timeout, command, stream, flags, update_version, failure_prefix, replacement)
        outcome = _finish_install(outcome, receipt, cleanup, stream)
        result = outcome.code
        works = outcome.launcher_works
        if result and works is None and replacement:
            works = command_works(replacement[1], flags)
        if register and works is not False and not outcome.rollback_failed:
            _register_service(register, stream, flags, report=not update_version or not result or outcome.launcher_works is True)
        if result and (update_version or replacement):
            updating = bool(update_version)
            message = failure_message(outcome, works, updating=updating)
            step = recovery_step(outcome, works, recovery, updating=updating)
            print(f"{message}. {step}" if step else f"{message}.", file=stream, flush=True)
        elif update_version:
            print(UPDATE_COMPLETE, file=stream, flush=True)
        elif not result and command[1:3] == ["tool", "install"]:
            print(INSTALL_COMPLETE, file=stream, flush=True)
    if result:
        return result
    for path in map(Path, purge):
        try:
            purge_folder(path)
        except OSError as error:
            result = 1
            if log:
                with suppress(OSError), open(log, "r+", encoding="utf-8") as stream:
                    stream.seek(0, os.SEEK_END)
                    print(f"{failure_prefix} could not remove {path}: {error}", file=stream)
    return result


def failure_message(outcome: InstallOutcome, works: bool | None, *, updating: bool) -> str:
    if outcome.rollback_failed:
        working_state = "Legion's command starts, but the previous version could not be restored."
    else:
        working_state = "The new version works." if outcome.launcher_works else "The previous version still works."
    state = working_state if works else "Legion's command does not work now."
    reason = outcome.reason
    close = CLOSE_FILES if outcome.rollback_failed or reason == MOVE_REFUSED or re.search(r"\(os error (?:5|32)\)", reason, re.IGNORECASE) else ""
    prefix = UPDATE_FAILURE_PREFIX if updating else INSTALL_FAILURE_PREFIX
    return " ".join(part for part in (prefix, state, f"{reason[:500].rstrip('. ')}.", close) if part).rstrip(".")


def recovery_step(outcome: InstallOutcome, works: bool | None, recovery: str | None, *, updating: bool) -> str | None:
    if outcome.receipt_failed:
        return "Make sure Legion can write or remove the source record at `.legion/uv-source`, then run `legion install`."
    if works:
        return "Run `legion update` again." if updating else "Run `legion install` again."
    return recovery


def _register_service(register: ServiceRegistration, stream: TextIO, flags: int, *, report: bool) -> None:
    try:
        result = subprocess.run(register["command"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False, creationflags=flags, timeout=register["timeout"])
    except (OSError, subprocess.TimeoutExpired):
        result = None
    if not report:
        return
    if result is not None and result.returncode == register["unavailable_code"]:
        print(register["skip"], file=stream, flush=True)
    elif result is None or result.returncode:
        output = result.stdout.decode("utf-8", errors="replace").strip() if result and result.stdout else ""
        print(port_problem(output) or register["warning"], file=stream, flush=True)


def port_problem(output: str) -> str | None:
    # Only the known diagnostic is safe to forward from the installed process.
    return output if re.fullmatch(r"Port [0-9]{1,5} is taken or blocked, so Legion is not running\. Choose another port in Options\.", output) else None


if __name__ == "__main__":
    sys.exit(main())
