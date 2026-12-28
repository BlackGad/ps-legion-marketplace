# Run the detached work with base Python so uv can replace Legion's environment.

import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack, suppress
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
REMOVAL_FAILURE_PREFIX = "legion removal failed:"
UPDATE_COMPLETE = "Legion updated."
INSTALL_COMPLETE = "Legion installed."
UPDATE_INSTALL_SECONDS = 180
SAVED_TOOL_FOLDER = "legion-previous"
_LOCKED_FILE = re.compile(r"""(failed to remove (?:directory|file) [`'"]?).*?([\\/](?:Scripts|legion\.exe)[`'"]?:.*\(os error (?:5|32)\))""", re.IGNORECASE)


class LauncherStartError(Exception):
    pass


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
    message = "Could not move Legion's files. Close programs using Legion. The installed files were left in place."
    if any(part.is_symlink() or part.is_junction() for part in (folder.parent, folder)):
        raise OSError(message)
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
        raise OSError(message) from None


def _remove_empty_save_folders(folder: Path) -> None:
    for directory in (folder, folder.parent):
        with suppress(OSError):
            directory.rmdir()


def replace_tool(tool: Path, launcher: Path, install: Callable[[], int], *, updating: bool = False, progress: Callable[[str], None] | None = None, flags: int = 0) -> int:
    paths = (launcher, tool) if updating or os.path.lexists(tool) else ()
    with ExitStack() as rollback:
        missing: list[Path] = []
        for path in paths:
            if os.path.lexists(path):
                rollback.callback(_restore, _save(path), path)
            else:
                missing.append(path)
        for path in missing:
            rollback.callback(purge_folder, path)
        result = install()
        if result == 0:
            rollback.pop_all()
            if updating:
                if not command_works(launcher, flags):
                    raise LauncherStartError("The new Legion version does not start")
                _remove_saved_files(tool, launcher, progress)
            else:
                clean_saved_files(tool, launcher, flags, progress)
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


def _restore(saved: Path, path: Path) -> None:
    if not os.path.lexists(saved):
        return
    purge_folder(path)
    saved.rename(path)
    _remove_empty_save_folders(saved.parent)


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


def _diagnostic_lines(output: bytes) -> list[str]:
    lines = output.decode("utf-8", errors="replace").splitlines()
    tail = []
    for raw in [line.strip() for line in lines if line.strip()][-8:]:
        line = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", raw)
        line = re.sub(r"(?i)\b[a-z][a-z0-9+.-]*://\S+", "[URL hidden]", line)
        line = _LOCKED_FILE.sub(r"\1...\2", line)
        line = re.sub(r"""(?i)([`'"])(?:[a-z]:[\\/]|\\\\|/).*?\1""", r"\1[path hidden]\1", line)
        line = re.sub(r"(?i)(?:[a-z]:[\\/]Users[\\/]|/(?:home|Users)/)[^\\/'`\"]+", "[home hidden]", line)
        line = re.sub(r"(?i)(?<![\w.])(?:[a-z]:[\\/]|\\\\|/)\S+", "[path hidden]", line)
        line = re.sub(r"(?i)\b(?:token|password|api[_-]?key|authorization)\s*[:=].*", "[credential hidden]", line)
        tail.append(line[:500])
    return tail


def _update_failure(code: int, output: bytes, stream: TextIO) -> str:
    lines = _diagnostic_lines(output)
    for line in lines:
        print(f"  uv: {line}", file=stream)
    locked = next((line for line in reversed(lines) if _LOCKED_FILE.search(line)), "")
    reason = locked or (lines[-1] if lines else "")
    reason = reason.lstrip(" ╰─▶├│×").removeprefix("error: ")
    detail = f"uv reported: {reason.rstrip('.')}." if reason else f"uv tool install exited {code}."
    if locked:
        detail += " A program is probably still using Legion's files. Close open Legion sessions and any Claude, Codex or Copilot windows using Legion."
    return detail


def _run(pids: list[int], timeout: float, command: list[str], stream: TextIO, flags: int, update_version: str | None, failure_prefix: str, replacement: tuple[Path, Path] | None) -> tuple[int, str]:
    detail = ""
    try:
        if update_version:
            print("Waiting for the Legion command to exit...", file=stream, flush=True)
        deadline = time.monotonic() + timeout
        for pid in pids:
            _wait_for_exit(pid, deadline)
        if command:

            def say(message: str) -> None:
                print(message, file=stream, flush=True)

            if update_version:
                print(f"Installing Legion {update_version}...", file=stream, flush=True)

                def install() -> int:
                    nonlocal detail
                    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=flags) as process:
                        try:
                            output, _ = process.communicate(timeout=UPDATE_INSTALL_SECONDS)
                        except subprocess.TimeoutExpired:
                            # A build child can still hold the pipe. Wait for uv without draining it again.
                            process.kill()
                            process.wait()
                            raise
                        code = process.wait()
                    if code:
                        detail = _update_failure(code, output, stream)
                    return code

                code = replace_tool(*replacement, install, updating=True, progress=say, flags=flags) if replacement else install()
            else:

                def run() -> int:
                    return subprocess.run(command, stdout=stream, stderr=stream, check=False, creationflags=flags).returncode

                code = replace_tool(*replacement, run, progress=say, flags=flags) if replacement else run()
                outcome = f"uv tool command exited {code}"
                print(f"\n{failure_prefix} {outcome}" if code else f"\n{outcome}", file=stream, flush=True)
            return code, detail
        print("purging legion folders", file=stream)
        return 0, ""
    except subprocess.TimeoutExpired:
        print(f"{FAILURE_PREFIX} installation timed out.", file=stream, flush=True)
        return 1, ""
    except OSError as error:
        message = str(error)
        if update_version:
            message = " ".join(_diagnostic_lines((error.strerror or message).encode("utf-8", errors="replace")))
        print(f"{failure_prefix} {message}", file=stream, flush=True)
        return 1, detail


def _record_source(path: str, content: str | None, stream: TextIO) -> int:
    try:
        if content is None:
            Path(path).unlink(missing_ok=True)
        else:
            Path(path).write_text(content, encoding="utf-8")
    except OSError as error:
        print(f"{FAILURE_PREFIX} could not record the installed source: {error.strerror or type(error).__name__}", file=stream)
        return 1
    return 0


def _replacement_identity(paths: tuple[Path, Path]) -> tuple[tuple[int, int], ...]:
    try:
        return tuple((info.st_dev, info.st_ino) for info in (path.stat() for path in paths))
    except OSError:
        return ()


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
        previous = _replacement_identity(replacement) if update_version and replacement else ()
        try:
            result, detail = _run(pids, timeout, command, stream, flags, update_version, failure_prefix, replacement)
        except LauncherStartError as error:
            print(f"{FAILURE_PREFIX} {error}.", file=stream, flush=True)
            if recovery:
                print(recovery, file=stream, flush=True)
            result = 1
            replacement = register = None
            detail = ""
        update_install_failed = bool(update_version and result)
        if not result and receipt:
            path, content = receipt
            result = _record_source(path, content, stream)
        for path in map(Path, cleanup):
            try:
                _remove(path)
            except OSError as error:
                if update_version:
                    if not result:
                        print(f"{FAILURE_PREFIX} could not remove temporary update files: {error.strerror or type(error).__name__}", file=stream, flush=True)
                        result = 1
                else:
                    print(f"legion handover could not remove {path}: {error}", file=stream)
        _finish_replacement(result, replacement, recovery, register, stream, flags, updating=bool(update_version), detail=detail, previous=previous, report_login=not update_install_failed)
        if update_version and not result:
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


def _finish_replacement(
    result: int,
    replacement: tuple[Path, Path] | None,
    recovery: str | None,
    register: ServiceRegistration | None,
    stream: TextIO,
    flags: int,
    *,
    updating: bool,
    detail: str,
    previous: tuple[tuple[int, int], ...],
    report_login: bool,
) -> None:
    if detail:
        works = replacement is not None and command_works(replacement[1], flags)
        restored = works and replacement is not None and bool(previous) and _replacement_identity(replacement) == previous
        outcome = "The previous version is back." if restored else "Legion could not put the previous version back into working order."
        next_step = "Run `legion update` again." if restored else recovery
        print(f"{UPDATE_FAILURE_PREFIX} {outcome} {detail} {next_step or ''}".rstrip(), file=stream, flush=True)
        if not works and replacement is not None:
            return
    elif result and replacement is not None:
        if not command_works(replacement[1], flags):
            print(recovery, file=stream, flush=True)
            return
        verb = "update" if updating else "install"
        print(f"Run `legion {verb}` again.", file=stream, flush=True)
    if register:
        _register_service(register, stream, flags, report=report_login)


def _register_service(register: ServiceRegistration, stream: TextIO, flags: int, *, report: bool) -> None:
    try:
        code = subprocess.run(register["command"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, creationflags=flags, timeout=register["timeout"]).returncode
    except (OSError, subprocess.TimeoutExpired):
        code = None
    if not report:
        return
    if code == register["unavailable_code"]:
        print(register["skip"], file=stream, flush=True)
    elif code != 0:
        print(register["warning"], file=stream, flush=True)


if __name__ == "__main__":
    sys.exit(main())
