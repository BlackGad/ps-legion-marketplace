# Run the detached work with base Python so uv can replace Legion's environment.

import json
import os
import shutil
import subprocess
import sys
import tempfile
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
REMOVAL_FAILURE_PREFIX = "legion removal failed:"
UPDATE_COMPLETE = "Legion updated."
INSTALL_COMPLETE = "Legion installed."
UPDATE_INSTALL_SECONDS = 180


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


def replace_tool(tool: Path, launcher: Path, install: Callable[[], int]) -> int:
    if not os.path.lexists(tool):
        return install()
    had_launcher = os.path.lexists(launcher)
    with ExitStack() as rollback:
        saved_paths: list[Path] = []
        for path in (launcher, tool):
            if not os.path.lexists(path):
                continue
            # A sibling keeps the rename on the same volume. uv must not see a receipt at its top level.
            saved = Path(tempfile.mkdtemp(prefix=".legion-update-", dir=path.parent)) / path.name
            try:
                path.rename(saved)
            except OSError:
                saved.parent.rmdir()
                raise OSError("Could not move Legion's files. Close programs using Legion. The installed files were left in place.") from None
            rollback.callback(_restore, saved, path)
            saved_paths.append(saved)
        if not had_launcher:
            rollback.callback(launcher.unlink, missing_ok=True)
        result = install()
        if result == 0:
            rollback.pop_all()
            for saved in reversed(saved_paths):
                _remove(saved)
                saved.parent.rmdir()
        return result


def _restore(saved: Path, path: Path) -> None:
    _remove(path)
    saved.rename(path)
    saved.parent.rmdir()


def command_works(launcher: Path, flags: int) -> bool:
    try:
        return (
            subprocess.run([str(launcher), "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, creationflags=flags, timeout=15).returncode == 0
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


def _run(pids: list[int], timeout: float, command: list[str], stream: TextIO, flags: int, update_version: str | None, failure_prefix: str, replacement: tuple[Path, Path] | None) -> int:
    try:
        if update_version:
            print("Waiting for the Legion command to exit...", file=stream, flush=True)
        deadline = time.monotonic() + timeout
        for pid in pids:
            _wait_for_exit(pid, deadline)
        if command:
            if update_version:
                print(f"Installing Legion {update_version}...", file=stream, flush=True)

                def install() -> int:
                    return subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, creationflags=flags, timeout=UPDATE_INSTALL_SECONDS).returncode

                code = replace_tool(*replacement, install) if replacement else install()
                if code:
                    print(f"{FAILURE_PREFIX} uv tool install exited {code}.", file=stream, flush=True)
            else:

                def run() -> int:
                    return subprocess.run(command, stdout=stream, stderr=stream, check=False, creationflags=flags).returncode

                code = replace_tool(*replacement, run) if replacement else run()
                outcome = f"uv tool command exited {code}"
                print(f"\n{failure_prefix} {outcome}" if code else f"\n{outcome}", file=stream, flush=True)
            return code
        print("purging legion folders", file=stream)
        return 0
    except subprocess.TimeoutExpired:
        print(f"{FAILURE_PREFIX} installation timed out.", file=stream, flush=True)
        return 1
    except OSError as error:
        detail = (error.strerror or str(error)) if update_version else str(error)
        print(f"{failure_prefix} {detail}", file=stream, flush=True)
        return 1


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
        result = _run(pids, timeout, command, stream, flags, update_version, failure_prefix, replacement)
        if not result and receipt:
            path, content = receipt
            try:
                if content is None:
                    Path(path).unlink(missing_ok=True)
                else:
                    Path(path).write_text(content, encoding="utf-8")
            except OSError as error:
                print(f"{FAILURE_PREFIX} could not record the installed source: {error}", file=stream)
                result = 1
        for path in map(Path, cleanup):
            try:
                _remove(path)
            except OSError as error:
                if update_version:
                    if not result:
                        print(f"{FAILURE_PREFIX} could not remove {path}: {error}", file=stream, flush=True)
                        result = 1
                else:
                    print(f"legion handover could not remove {path}: {error}", file=stream)
        _finish_replacement(result, replacement, recovery, register, stream, flags)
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


def _finish_replacement(result: int, replacement: tuple[Path, Path] | None, recovery: str | None, register: ServiceRegistration | None, stream: TextIO, flags: int) -> None:
    if result and replacement is not None:
        if not command_works(replacement[1], flags):
            print(recovery, file=stream, flush=True)
            return
        print("Run `legion update` again.", file=stream, flush=True)
    if register:
        _register_service(register, stream, flags)


def _register_service(register: ServiceRegistration, stream: TextIO, flags: int) -> None:
    try:
        code = subprocess.run(register["command"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, creationflags=flags, timeout=register["timeout"]).returncode
    except (OSError, subprocess.TimeoutExpired):
        code = None
    if code == register["unavailable_code"]:
        print(register["skip"], file=stream, flush=True)
    elif code != 0:
        print(register["warning"], file=stream, flush=True)


if __name__ == "__main__":
    sys.exit(main())
