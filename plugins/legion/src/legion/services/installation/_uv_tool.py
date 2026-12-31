# uv installs Legion from the plugin copy, using its version and locked dependencies.

import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import nullcontext, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Optional

import psutil

from legion.core import (
    _process,
    _self_replacement,
    _service_contract,
    _settings_io,
    _stop_event,
)
from legion.core._atomic_write import retry_busy
from legion.core._home import (
    owner_path_safe,
    path_contains,
    resolve_directory,
    same_path,
    settings_path,
)
from legion.core._plugin import DEFAULT_SOURCE
from legion.core._run import (
    CommandTimeoutError,
    display_command,
    hidden_creation_flags,
    launch_environment,
    run_command,
)
from legion.core._service_contract import login_fenced
from legion.core._settings_models import PluginManifest
from legion.services.dispatch import (
    DispatchError,
    dispatch_lock,
    pending_containers,
    read_dispatches,
    reconcile,
    record_update_stop,
)
from legion.services.dispatch._journal import (
    COLLECT_COMMAND,
    FORGET_CONTAINER_HINT,
    Dispatch,
)
from legion.services.installation import _handover, _user_path
from legion.services.installation._command_plan import CommandPlan
from legion.services.installation._constraints import export_constraints
from legion.services.installation._installed_host import (
    REMOVE_SERVICE,
    InstalledHost,
)
from legion.services.post.letters import check_store_format, PostError, read_plugin_format

UV_MISSING = "uv is missing. Ask the owner before installing it, then run the legion installer again."
TOOL = "legion"
STOP_NOTICE = "stop     running legion sessions (mcp servers and runs) end first"
STOP_PROGRESS = "Waiting for running Legion sessions to exit..."
HANDOVER_LOG = Path(".legion/temp/uv-tool.log")
SOURCE_RECEIPT = Path(".legion/uv-source")


@dataclass(frozen=True)
class Result:
    state: Literal["previewed", "already done", "installed", "on PATH", "not on PATH", "scheduled", "removed", "service setup finished", "skipped"]
    lines: tuple[str, ...]


@dataclass(frozen=True)
class HandoverFailure:
    kind: Literal["install", "uninstall"]
    message: str = ""


class UvToolError(ValueError):
    def __init__(self, message: str, *, recovery: str | None = None) -> None:
        super().__init__(f"{message}. {recovery}" if recovery else message)
        self.recovery = recovery


def find_uv() -> Optional[str]:
    return shutil.which("uv")


def plugin_version(plugin_root: Path) -> str:
    try:
        return PluginManifest.model_validate_json((plugin_root / "plugin.json").read_text(encoding="utf-8-sig")).version
    except ValueError as error:
        raise UvToolError(str(error)) from error


# The version of the installed legion tool, or None when uv lists none.
def installed_version(uv: str, *, updating: bool = False) -> Optional[str]:
    result = run_command(uv, ["tool", "list"], timeout=30)
    if result.exit_code != 0:
        if updating:
            raise UvToolError(f"Could not list installed uv tools (exit {result.exit_code}). Check uv and retry.")
        return None
    for line in result.output.splitlines():
        words = line.split()
        if len(words) > 1 and words[0] == TOOL and words[1].startswith("v"):
            return words[1].removeprefix("v")
    return None


def bin_directory(uv: str) -> Optional[Path]:
    result = run_command(uv, ["tool", "dir", "--bin"])
    return Path(result.output.strip()) if result.exit_code == 0 and result.output.strip() else None


def _tool_directory(uv: str) -> Optional[Path]:
    result = run_command(uv, ["tool", "dir"])
    return resolve_directory(Path(result.output.strip())) / TOOL if result.exit_code == 0 and result.output.strip() else None


def path_missing(uv: str) -> bool:
    folder = bin_directory(uv)
    return folder is not None and not path_contains(_saved_path(), folder)


def _saved_path() -> str:
    if sys.platform == "win32":
        return os.pathsep.join(_user_path.persistent_folders())
    return os.environ.get("LEGION_BOOTSTRAP_PATH", os.environ.get("PATH", ""))


# The lock file's exact versions, written into a folder of its own, which the caller removes.
def _write_constraints(uv: str, plugin_root: Path, extras: list[str], *, updating: bool = False) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="legion-constraints-"))
    try:
        (folder / "constraints.txt").write_text(export_constraints(plugin_root, uv, extras=extras), encoding="utf-8")
    except CommandTimeoutError:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    except (RuntimeError, OSError) as error:
        shutil.rmtree(folder, ignore_errors=True)
        if updating:
            if isinstance(error, RuntimeError):
                raise UvToolError("Could not export the locked dependencies. Check that uv can read the plugin's lockfile and retry.") from None
            raise UvToolError(f"Could not prepare the locked dependencies ({error.strerror or type(error).__name__}).") from None
        raise UvToolError(str(error)) from error
    return folder


# True when this process runs from the legion tool itself, whose files uv is about to replace.
def running_from_tool(folder: Path | None) -> bool:
    return folder is not None and same_path(resolve_directory(Path(sys.prefix)), resolve_directory(folder))


def dispatch_stop_warnings(home: Path) -> list[str]:
    try:
        reconcile(home)
        return [
            f"Warning: dispatch {row.id} ({row.account}, started {row.started or 'pending'}) will be stopped and force-ended "
            f"if it is still running after {_stop_event.WAIT_SECONDS:g} seconds. "
            f"In the Guardian session for the dispatch's repository, run {COLLECT_COMMAND} {row.id} before reusing its worktree."
            for row in read_dispatches(home, include_update_stopped=True)
            if row.state != "stopped" or _dispatch_runner(row) is not None
        ]
    except (DispatchError, ValueError, psutil.Error) as error:
        raise UvToolError(str(error)) from error


def require_no_active_dispatches(home: Path) -> None:
    try:
        reconcile(home)
        active = read_dispatches(home)
        _require_container_cleanup(home)
    except (DispatchError, ValueError) as error:
        raise UvToolError(str(error)) from error
    if active:
        ids = ", ".join(row.id for row in active)
        raise UvToolError(f"uninstall refused while there are active dispatches: {ids}; let them finish and try again")


def _require_container_cleanup(home: Path) -> None:
    pending = pending_containers(home)
    if pending:
        ids = ", ".join(row["id"] for row in pending)
        hint = FORGET_CONTAINER_HINT.format(id="<dispatch-id>")
        raise UvToolError(f"Contained container cleanup is pending for dispatches {ids}. Retry shortly if startup is still in progress or bring the same Docker engine online. Otherwise, {hint}.")


# Raise the stop event in order with dispatch admission, then wait for processes to exit.
def stop_running(home: Path, *, updating: bool = False, removing: bool = False) -> None:
    if not owner_path_safe(_stop_event.stop_path(home), home):
        raise UvToolError("The legion stop file path contains a link; resolve it before continuing")
    stopping = False
    try:
        with dispatch_lock(home, remove_new_file=removing) if updating or removing else nullcontext():
            if removing:
                require_no_active_dispatches(home)
            if updating:
                reconcile(home)
            runners = tuple(runner for _, runner in _dispatch_runners(home)) if updating else ()
            stopping = True
            remaining = set(_stop_event.stop_all(home, timeout=_stop_event.WAIT_SECONDS, updating=updating, runners=runners))
            dispatch_survivors: dict[int, str] = {}
            if updating:
                dispatch_survivors = _force_stop_dispatches(home)
                remaining.update(dispatch_survivors)
                remaining = {pid for pid in remaining if _pid_still_running(pid)}
                reconcile(home, after_update_stop=True)
                _require_container_cleanup(home)
        if remaining:
            ids = ", ".join(f"{pid} (dispatch {dispatch_survivors[pid]})" if pid in dispatch_survivors else str(pid) for pid in sorted(remaining))
            raise UvToolError(f"legion is still running after {_stop_event.WAIT_SECONDS:g} seconds (process {ids}); close those sessions and run the command again")
    except (DispatchError, psutil.Error) as error:
        if stopping:
            _stop_event.clear_stop(home)
        raise UvToolError(str(error)) from error
    except BaseException:
        if stopping:
            _stop_event.clear_stop(home)
        raise


def _pid_still_running(pid: int) -> bool:
    with suppress(psutil.NoSuchProcess):
        return _stop_event.still_running(psutil.Process(pid))
    return False


def _dispatch_runner(row: Dispatch) -> psutil.Process | None:
    if row.runner_pid is None or row.runner_started is None:
        return None
    with suppress(psutil.NoSuchProcess):
        runner = psutil.Process(row.runner_pid)
        if runner.create_time() == row.runner_started and _stop_event.still_running(runner):
            return runner
    return None


def _dispatch_runners(home: Path) -> Iterator[tuple[Dispatch, psutil.Process]]:
    for row in read_dispatches(home, include_update_stopped=True):
        if (runner := _dispatch_runner(row)) is not None:
            yield row, runner


def _force_stop_dispatches(home: Path) -> dict[int, str]:
    caller = os.getpid()
    protected = {caller, *(process.pid for process in _process.ancestors(caller))}
    remaining = {}
    for row, runner in _dispatch_runners(home):
        if runner.pid in protected:
            remaining[runner.pid] = row.id
            continue
        # Record the stop before signalling so the runner cannot overwrite the outcome.
        record_update_stop(home, row)
        with suppress(psutil.AccessDenied, psutil.NoSuchProcess):
            _process.end_tree(runner)
        if _stop_event.still_running(runner):
            remaining[runner.pid] = row.id
    return remaining


def _hand_over(
    home: Path,
    command: list[str],
    cleanup: list[Path],
    purge: list[Path],
    receipt: tuple[Path, str | None] | None = None,
    *,
    update_version: str | None = None,
    register: Optional[_handover.ServiceRegistration] = None,
    replacement: tuple[Path, Path] | None = None,
) -> None:
    log = home / HANDOVER_LOG
    if not owner_path_safe(log, home):
        if command:
            raise UvToolError("The uv tool log path contains a link; resolve it before continuing")
        # A cleanup-only purge can remove the link without writing through it.
        _handover.start(command, cleanup, purge=purge, log=None)
        return
    if purge and log.parent not in purge and log.parent.parent not in purge:
        # Keeping the hub can leave a new log directory outside the original purge list.
        purge = [*purge, log.parent]
    _handover.start(
        command,
        cleanup,
        purge=purge,
        log=log,
        receipt=receipt,
        update_version=update_version,
        register=register,
        replacement=replacement,
        recovery=bootstrap_recovery(updating=bool(update_version)) if replacement else None,
    )


def handover_failed(home: Path) -> bool:
    failure = handover_failure(home)
    return failure is not None and failure.kind == "install"


def handover_failure(home: Path) -> HandoverFailure | None:
    log = home / HANDOVER_LOG
    if not owner_path_safe(log, home):
        return None
    try:
        with log.open("rb") as stream:
            stream.seek(max(0, os.fstat(stream.fileno()).st_size - 4096))
            for line in reversed(stream.read(4096).splitlines()):
                if line in (_handover.UPDATE_COMPLETE.encode("ascii"), _handover.INSTALL_COMPLETE.encode("ascii")):
                    break
                if line.startswith((_handover.UPDATE_FAILURE_PREFIX.encode("ascii"), _handover.INSTALL_FAILURE_PREFIX.encode("ascii"))):
                    return HandoverFailure("install", line.decode("utf-8", errors="replace"))
                if line.startswith(_handover.FAILURE_PREFIX.encode("ascii")):
                    return HandoverFailure("install")
                if line.startswith(_handover.REMOVAL_FAILURE_PREFIX.encode("ascii")):
                    return HandoverFailure("uninstall")
    except OSError:
        pass
    return None


def record_install_complete(home: Path) -> None:
    if handover_failure(home):
        _record_install_line(home, _handover.INSTALL_COMPLETE)


def _record_install_line(home: Path, line: str) -> None:
    log = home / HANDOVER_LOG
    if owner_path_safe(log, home):
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as stream:
            print(f"\n{line}", file=stream)


def descriptor_recovery() -> str:
    return f"Legion could not read its tool descriptions and needs the install line `{install_line()}`."


def install_line(*, updating: bool = False) -> str:
    source = f"https://raw.githubusercontent.com/{DEFAULT_SOURCE}/main"
    if sys.platform == "win32":
        return f"& ([scriptblock]::Create((irm {source}/install.ps1)))" + (" -Update" if updating else "")
    return f"curl -fsSL {source}/install.sh | sh" + (" -s -- --update" if updating else "")


def bootstrap_recovery(*, updating: bool = True) -> str:
    shell = "PowerShell" if sys.platform == "win32" else "your shell"
    return f"Run `{install_line(updating=updating)}` in {shell}."


def _has_bootstrap_path() -> bool:
    return sys.platform != "win32" and "LEGION_BOOTSTRAP_PATH" in os.environ


def from_bootstrap() -> bool:
    return os.environ.get("LEGION_BOOTSTRAP_POWERSHELL") == "1" or _has_bootstrap_path()


def reachable() -> bool:
    if _has_bootstrap_path():
        return shutil.which(TOOL, path=_saved_path()) is not None
    return shutil.which(TOOL, path=launch_environment().get("PATH", "")) is not None or (sys.platform == "win32" and shutil.which(TOOL, path=_saved_path()) is not None)


def command_path_missing() -> bool:
    if sys.platform == "win32" and _service_contract.installed_command() and (uv := find_uv()):
        return path_missing(uv)
    return False


def path_repair_needed(uv: str) -> bool:
    return (not reachable() or (sys.platform == "win32" and _service_contract.installed_command())) and path_missing(uv)


def path_notice(uv: str, version: str) -> str | None:
    if reachable():
        return None
    folder = bin_directory(uv)
    return f"legion command {version} is installed but not on PATH in this terminal. Open a new terminal. If legion is still unavailable, add {folder or "uv's tool folder"} to your PATH."


def _path_result(uv: str, version: str, *, update_shell: bool) -> str | None:
    if update_shell and path_missing(uv):
        env = launch_environment() | {"PATH": _saved_path()} if _has_bootstrap_path() else None
        run_command(uv, ["tool", "update-shell"], env=env)
    return path_notice(uv, version)


def _service_for(uv: str, home: Path) -> Optional[InstalledHost]:
    return None if login_fenced() else InstalledHost(uv, home)


def plan_command(uv: str, root: Path, home: Path, receipt: str | None, *, updating: bool = False, update_shell: bool = False, worker: bool = False) -> CommandPlan:
    version = plugin_version(root)
    installed = installed_version(uv, updating=updating)
    extras = ["mcp"] if worker else ["mcp", "host"]
    service = _service_for(uv, home) if "host" in extras else None
    path = home / SOURCE_RECEIPT
    refresh = handover_failed(home)
    if not refresh and receipt is not None:
        refresh = not owner_path_safe(path, home) or not path.is_file() or retry_busy(lambda: path.read_text(encoding="utf-8")) != receipt
    if not refresh and not updating and installed is not None and not reachable() and (folder := bin_directory(uv)) is not None:
        refresh = shutil.which(TOOL, path=str(folder)) is None
    if not refresh and not updating and installed == version:
        refresh = (service or InstalledHost(uv, home)).descriptors_damaged()
    if not refresh and installed == version and from_bootstrap() and (folder := bin_directory(uv)) is not None:
        refresh = not _handover.command_works(_launcher_in(folder), hidden_creation_flags())
    if refresh:
        installed = None
    check = service.check() if service is not None and installed == version else None
    repair_path = installed == version and update_shell and path_repair_needed(uv)
    return CommandPlan(uv, version, installed, extras, service, check, receipt, updating, update_shell, repair_path)


def preview_command(root: Path, plan: CommandPlan) -> list[str]:
    lines = [STOP_NOTICE, display_command(_install_command(plan.uv, root, plan.extras, "<exported uv.lock>"))] if plan.replace else []
    if (plan.replace and plan.update_shell) or plan.repair_path:
        lines.append(display_command([plan.uv, "tool", "update-shell"]))
    return lines


def check_home_path(home: Path) -> None:
    if not owner_path_safe(home / ".legion", home):
        raise _settings_io.SettingsError("The legion folder contains a link; resolve it before installing")


def install(
    plugin_root: Path,
    home: Path,
    *,
    updating: bool = False,
    progress: Callable[[str], None],
    receipt: str | None = None,
    worker: bool = False,
) -> Result:
    uv = find_uv()
    if uv is None:
        raise UvToolError(UV_MISSING)
    plan = plan_command(uv, plugin_root, home, receipt, updating=updating, worker=worker)
    if notice := plan.notice:
        progress(notice)
    result = apply_command(plugin_root, home, plan, progress)
    if not updating and result.state != "scheduled":
        record_install_complete(home)
    return result


# Updating the shell profile or saved PATH requires the owner's approval.
def apply_command(root: Path, home: Path, plan: CommandPlan, progress: Callable[[str], None]) -> Result:
    check_home_path(home)
    with _settings_io.writer(home, require_existing=False):
        if settings_path(home).is_file():
            _settings_io.load_or_empty(home, references=plan.updating or "host" not in plan.extras)
    uv, version = plan.uv, plan.version
    if plan.replace:
        if scheduled := _replace(root, home, plan, progress):
            return Result("scheduled", (scheduled,))
        record_install_complete(home)
        instruction = _path_result(uv, version, update_shell=plan.update_shell)
        return Result("not on PATH", (instruction,)) if instruction else Result("installed", (f"legion command {version} installed",))
    service_result = None
    if (service := plan.service_to_start) is not None:
        service_result = Result("service setup finished", ("Legion service setup finished.",)) if service.register(progress) else Result("skipped", (service.warning,))
    if plan.repair_path:
        instruction = _path_result(uv, version, update_shell=True)
        return Result("not on PATH", (instruction,)) if instruction else Result("on PATH", (f"legion command {version} is on PATH.",))
    return service_result or Result("already done", (f"skip: legion command {version} (already done)",))


def _install_command(uv: str, root: Path, extras: list[str], constraints: str) -> list[str]:
    return [uv, "tool", "install", f"{root}[{','.join(extras)}]", "--constraints", constraints, "--reinstall"]


def _check_replacement_store(plugin_root: Path, home: Path, progress: Callable[[str], None]) -> None:
    try:
        if (post_format := read_plugin_format(plugin_root)) is not None and (notice := check_store_format(home, {post_format})):
            progress(notice)
    except PostError as error:
        retry = " Run legion update again after you resolve the letter store problem." if error.code == "unavailable" else ""
        raise UvToolError(f"{error} The old Legion command is still installed.{retry}") from None
    except (OSError, ValueError):
        raise UvToolError("Could not read how the new plugin stores letters. The old Legion command is still installed. Run legion update again.") from None


def _launcher_in(folder: Path) -> Path:
    return resolve_directory(folder) / ("legion.exe" if sys.platform == "win32" else TOOL)


def _tool_paths(uv: str) -> tuple[Path, Path] | None:
    tool, bin_folder = _tool_directory(uv), bin_directory(uv)
    if tool is not None and bin_folder is not None:
        return tool, _launcher_in(bin_folder)
    return None


def saved_tool_paths(uv: str) -> tuple[Path, Path] | None:
    if (paths := _tool_paths(uv)) and _handover.has_saved_files(*paths):
        return paths
    return None


def clean_saved_tool(paths: tuple[Path, Path], progress: Callable[[str], None]) -> str:
    _handover.clean_saved_files(*paths, hidden_creation_flags(), progress)
    return "already done"


def _install_replacement(command: list[str], paths: tuple[Path, Path], plan: CommandPlan, self_replacement: bool, progress: Callable[[str], None]) -> _handover.InstallOutcome:
    outcome = _handover.InstallOutcome(0, launcher_works=True)

    def install_command() -> int:
        nonlocal outcome
        if self_replacement:
            _self_replacement.tool_environment_retired = True
        lines: list[str] = []

        def report(line: str) -> None:
            lines.append(line)
            if "is not on your PATH" not in line:
                progress(_handover.hide_private_details(line))

        result = run_command(plan.uv, command[1:], progress=None if plan.updating else report)
        if result.exit_code:
            reason = _handover.uv_reason("\n".join(lines) or result.error or result.output, result.exit_code, timed_out=result.timed_out)
            outcome = _handover.InstallOutcome(result.exit_code, reason)
        return result.exit_code

    try:
        _handover.replace_tool(*paths, install_command, updating=plan.updating, progress=progress, flags=hidden_creation_flags())
    except CommandTimeoutError:
        return _handover.InstallOutcome(1, _handover.uv_reason("", 1, timed_out=True))
    except (OSError, _handover.LauncherStartError) as error:
        return _handover.install_error(error, outcome.reason)
    return outcome


def _replace(plugin_root: Path, home: Path, plan: CommandPlan, progress: Callable[[str], None]) -> str | None:
    uv, version, updating, service = plan.uv, plan.version, plan.updating, plan.service
    if (paths := _tool_paths(uv)) is None:
        raise UvToolError("Could not find uv's tool and command directories. Check uv and retry.")
    self_replacement = running_from_tool(paths[0])
    detached = sys.platform == "win32" and self_replacement
    progress(STOP_PROGRESS)
    stop_running(home, updating=updating)
    folder: Optional[Path] = None
    handed_over = False
    restart_service = None
    try:
        if service is not None and not service.change_existing("stop"):
            raise UvToolError(
                "Legion could not confirm that the service stopped, so the command was left in place",
                recovery="Sign out or restart the computer, then run this command again",
            )
        restart_service = None if plan.service_check == _service_contract.CHECK_UNAVAILABLE else service
        _check_replacement_store(plugin_root, home, progress)
        progress(f"Preparing dependencies for Legion {version}..." if updating else f"Preparing locked dependencies for legion {version}...")
        folder = _write_constraints(uv, plugin_root, plan.extras, updating=updating)
        command = _install_command(uv, plugin_root, plan.extras, str(folder / "constraints.txt"))
        source_file = home / SOURCE_RECEIPT
        if not owner_path_safe(source_file, home):
            raise UvToolError("The uv source receipt path contains a link; resolve it before installing")
        if detached:
            if plan.update_shell and path_missing(uv):
                run_command(uv, ["tool", "update-shell"])
            cleanup = [folder, _stop_event.stop_path(home)]
            registration = restart_service.registration() if restart_service is not None else None
            _hand_over(home, command, cleanup, [], (source_file, plan.receipt), update_version=version if updating else None, register=registration, replacement=paths)
            handed_over = True
            if updating:
                return f"Legion command replacement scheduled. Check {home / HANDOVER_LOG} before restarting."
            return f"legion command {version} replacement scheduled. Check the result in {home / HANDOVER_LOG}."
        progress(f"Installing Legion {version}..." if updating else f"Installing legion {version} with uv...")

        outcome = _install_replacement(command, paths, plan, self_replacement, progress)
        if not outcome.code:
            outcome = _handover.record_source(source_file, plan.receipt)
        if outcome.code:
            works = outcome.launcher_works
            if works is None:
                works = (updating or paths[0].is_dir()) and _handover.command_works(paths[1], hidden_creation_flags())
            if not works or outcome.rollback_failed:
                restart_service = None
            message = _handover.failure_message(outcome, works, updating=updating)
            step = _handover.recovery_step(outcome, works, bootstrap_recovery(updating=updating), updating=updating)
            failure = UvToolError(message, recovery=step)
            with suppress(OSError):
                _record_install_line(home, str(failure))
            raise failure
    except CommandTimeoutError:
        raise UvToolError(f"timed out while preparing or installing Legion {version}") from None
    finally:
        if not handed_over:
            try:
                _stop_event.clear_stop(home)
            finally:
                if folder is not None:
                    _handover.remove_temporary(folder, progress)
                if restart_service is not None:
                    restart_service.register(progress)
    return None


def _uv_for_removal(home: Path) -> str | None:
    uv = find_uv()
    if uv is None and os.path.lexists(home / _service_contract.SERVICE_FOLDER):
        raise UvToolError("Legion could not confirm removal of the service. Restore uv on PATH and run uninstall again.")
    return uv


def prepare_uninstall(home: Path) -> None:
    uv = _uv_for_removal(home)
    stop_running(home, removing=True)
    try:
        service = _service_for(uv, home) if uv is not None else None
        if service is not None and not service.change_existing("unregister"):
            raise UvToolError("Legion could not confirm removal of the service from login, so uninstall stopped.")
    except BaseException:
        _stop_event.clear_stop(home)
        raise


# Remove the tool and any approved folders after exit. The helper also lifts the stop event.
def uninstall(home: Path, dry_run: bool = False, *, stopped: bool = False, purge: list[Path] | None = None, progress: Callable[[str], None] | None = None) -> Result | None:
    uv = _uv_for_removal(home)
    command = [uv, "tool", "uninstall", TOOL] if uv is not None and installed_version(uv) is not None else []
    purge = purge or []
    if not (command or purge):
        return None
    if dry_run:
        return Result("previewed", (REMOVE_SERVICE, display_command(command))) if command else None
    if not stopped:
        prepare_uninstall(home)
        stopped = True
    if sys.platform != "win32":
        try:
            if command:
                if progress:
                    progress("Removing the legion command with uv...")
                if running_from_tool(_tool_directory(command[0])):
                    _self_replacement.tool_environment_retired = True
                result = run_command(command[0], command[1:], progress=progress)
                if result.exit_code:
                    raise UvToolError(f"uv tool uninstall exited {result.exit_code}")
                retry_busy(lambda: (home / SOURCE_RECEIPT).unlink(missing_ok=True))
            for path in purge:
                if progress:
                    progress(f"Removing {path}...")
                _handover.purge_folder(path)
        finally:
            if stopped:
                _stop_event.clear_stop(home)
        line = "legion command removed and Legion data purged." if command and purge else "legion command removed." if command else "Legion data purged."
        return Result("removed", (line,))

    try:
        _hand_over(home, command, [_stop_event.stop_path(home)] if stopped else [], purge)
    except BaseException:
        if stopped:
            _stop_event.clear_stop(home)
        raise
    if purge:
        line = "legion command removal scheduled, followed by Legion data removal." if command else "Legion folder removal scheduled."
        return Result("scheduled", (line,))
    return Result("scheduled", (f"legion command removal scheduled. Check the result in {home / HANDOVER_LOG}.",))
