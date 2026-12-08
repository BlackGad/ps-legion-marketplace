import shlex
import sys
import time
from pathlib import Path

from legion.core import _guardian_state, _home, _settings_io
from legion.core._guardian_state import GuardianStateError
from legion.services.channels import _overseer, _teams
from legion.services.lifecycle import _lifecycle, _self_update
from legion.services.repository import _lease, _repository


def _shell_path(path: Path) -> str:
    if sys.platform == "win32":
        return "'" + str(path).replace("'", "''") + "'"
    return shlex.quote(str(path))


def _child_failure(home: Path, launch: _overseer.Launch, code: int) -> str:
    log = _overseer._wake_log(launch)
    try:
        if _home.owner_path_safe(log, home):
            lines = log.read_text(encoding="utf-8").strip().splitlines()
            if "teams" not in launch.channels:
                log.unlink()
            if lines:
                return lines[-1]
    except OSError:
        pass
    return f"exited with code {code} before taking a lease"


def wake(home: Path, guardian: str, repo: Path, *, account: str | None, report: Path | None) -> list[str]:
    _home.check_guardian_id(guardian)
    _guardian_state.require_no_update(home)
    repo = _home.resolve_directory(_repository.code_root(repo))
    for entry in _guardian_state.observe(home, ()).awake:
        if entry.guardian == guardian:
            if _home.same_path(_home.resolve_directory(Path(entry.repo_key)), repo):
                return [f"skip: wake {guardian} (already awake in {repo})"]
            raise GuardianStateError(f"{guardian} is awake in {entry.repo_key}; close it first")
    project = repo / _repository.PROJECT_FILE
    if not project.is_file():
        raise GuardianStateError(f"{repo} is not set up; run legion in that repository")
    _overseer._validate_project(project)
    _overseer._check_admission(repo, home, guardian, _repository.read_guardian(repo, home))
    report = _home.full_path(report) if report is not None else None
    launch = None
    try:
        launch = _overseer.fresh_launch(repo, home, _settings_io.load(home), guardian, account, report=report)
        child = _overseer.open_detached(repo, launch)
    except _teams.TeamsError as error:
        _overseer.log_wake_refusal(home, error, launch=launch)
        raise GuardianStateError(str(error)) from None
    except OSError as error:
        raise GuardianStateError(f"{guardian} did not start: {error}") from None

    deadline = time.monotonic() + _lifecycle.update_timeout(_self_update.LEASE_SECONDS)
    while True:
        lease = _lease.state(repo).lease
        if lease is not None and lease.launch_id == launch.launch_id:
            connection = ", ".join(f"channel {channel}" for channel in launch.channels.values()) or "console only"
            return [f"woke: {guardian} in {repo} on {launch.account}, {connection}"]
        if child is not None and (code := child.poll()) is not None:
            raise GuardianStateError(f"{guardian} did not start: {_child_failure(home, launch, code)}")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            command = f"legion guardian wake {guardian} {_shell_path(repo)} --account {launch.account}"
            if report is not None:
                command += f" --report {_shell_path(report)}"
            raise GuardianStateError(f"{guardian} started but took no lease in {int(_self_update.LEASE_SECONDS)} s; check legion status, then run {command}")
        time.sleep(min(0.05, remaining))
