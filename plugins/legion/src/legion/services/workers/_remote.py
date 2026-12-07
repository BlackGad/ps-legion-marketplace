# The worker side of the SSH exchange. Its replies travel on stdout, separate from SSH diagnostics.

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal
from uuid import uuid4

from legion.core import _exchange_archive, _home, _settings_io
from legion.core._attachment_inbox import INBOX
from legion.core._atomic_write import atomic_write_bytes
from legion.core._run import _native_command
from legion.core._settings_models import NAME_PATTERN, Agent
from legion.services.accounts import _accounts, _launchers, _remove
from legion.services.accounts._account_command import AccountCommand
from legion.core._skill_limits import load_limits
from legion.services.limits.limit_probes import PROBE_SECONDS, probe_account_environment
from legion.services.workers import _lifetime, _supervise

_OS = {"win32": "windows", "linux": "linux", "darwin": "macos"}
_HEX_ID = r"[0-9a-f]{32}"
_PROTOCOL = r"[0-9]{1,9}"
_PATTERNS = {
    "identity": _HEX_ID,
    "token": _HEX_ID,
    "account": NAME_PATTERN,
    "tool": r"claude|codex",
    "commit": r"[0-9a-f]{40}|[0-9a-f]{64}",
}
_ACCOUNT_VERBS = {"account", "account-add", "account-remove", "signin", "probe"}
_RUN_VERBS = {"stage", "start", "state", "result", "stop", "discard", "progress"}
_OPERANDS = dict(_exchange_archive.VERBS)


class RemoteRefusalError(Exception):
    pass


def _checked_path(home: Path, path: Path) -> Path:
    if not _home.owner_path_safe(path, home):
        raise RemoteRefusalError("worker run path contains a link")
    return path


def _identity_file(root: Path, home: Path) -> Path:
    return _checked_path(home, root / "identity")


def _read_identity(path: Path) -> str | None:
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise RemoteRefusalError("worker identity file is invalid")
        with path.open("rb") as source:
            value = source.read(34)
    except FileNotFoundError:
        return None
    if not re.fullmatch(rb"[0-9a-f]{32}\n", value):
        raise RemoteRefusalError("worker identity file is invalid")
    return value[:32].decode("ascii")


def _enroll(path: Path) -> str:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    identity = uuid4().hex
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = _read_identity(path)
        if existing is None:
            raise RemoteRefusalError("worker identity file is invalid") from None
        return existing
    with os.fdopen(descriptor, "w", encoding="ascii", newline="\n") as stream:
        stream.write(f"{identity}\n")
    return identity


def worker_account(home: Path, account: str) -> tuple[Literal["absent", "ok", "mismatch"], Agent | None]:
    if not _home.owner_path_safe(_home.settings_path(home), home):
        raise RemoteRefusalError("worker settings path contains a link")
    agent = next((entry for entry in _settings_io.load_or_empty(home).agents if entry.id == account), None)
    if agent is None:
        return "absent", None
    if agent.tool not in ("claude", "codex") or agent.worker or agent.provider or agent.command or agent.guest:
        return "mismatch", agent
    wanted = home / ".legion" / "agents" / account
    configured = _home.home_path(agent.config_dir, home)
    if not _home.owner_path_safe(wanted, home) or not _home.same_path(_home.resolve_directory(configured), _home.resolve_directory(wanted)):
        return "mismatch", agent
    return "ok", agent


def _account(home: Path, verb: str, account: str, requested_tool: str | None) -> int:
    state, agent = worker_account(home, account)
    if verb == "account":
        print(json.dumps({"state": state, "tool": agent.tool if agent else None}))
        return 0
    if verb == "account-add" and requested_tool is not None and state == "absent":
        _accounts.add_subscription(home, account, requested_tool)
        print("added")
        return 0
    if verb == "account-remove" and state == "absent":
        print(f"skip: account remove {account} (already done)")
        return 0
    if state != "ok" or agent is None or (requested_tool is not None and requested_tool != agent.tool):
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    if verb == "account-add":
        print(f"skip: account {account} (already done)")
    elif verb == "account-remove":
        _remove.remove(home, account)
        print("removed")
    elif verb == "probe" and agent.tool == "claude":
        folder = _home.resolve_directory(_home.home_path(agent.config_dir, home))
        reader = load_limits(agent.tool)
        print(json.dumps(reader.read_usage(str(folder), time.monotonic() + PROBE_SECONDS)))
    else:
        tool = _accounts.get_tool(agent.tool)
        program, prefix = _launchers.command_prefix(_launchers.target(agent, tool, home))
        folder = _home.resolve_directory(_home.home_path(agent.config_dir, home))
        account_command = AccountCommand(program, prefix, {tool.config_env: str(folder)})
        if verb == "signin":
            return 0 if subprocess.run(_native_command(str(program), prefix), env=account_command.environment(), check=False).returncode == 0 else 1
        reader = load_limits(tool.id)
        command = _native_command(str(program), [*prefix, *reader.ARGUMENTS])
        try:
            with tempfile.TemporaryDirectory(prefix="legion-limits-") as scratch:
                cwd = Path(scratch)
                environment = probe_account_environment(account_command, tool.config_env, cwd)
                with _lifetime.own(command, cwd=cwd, env=environment, stdin=0, stdout=1) as owned:
                    return 0 if _lifetime.wait_bounded(owned, timeout=PROBE_SECONDS) == 0 else 1
        except subprocess.TimeoutExpired:
            raise RemoteRefusalError("worker probe timed out") from None
    return 0


def _retry_readonly(run: Path, function: Callable[..., object], name: str, error: BaseException) -> None:
    # Git and the archive may leave read-only files. Change only a regular file owned by this run.
    path = Path(name)
    if sys.platform != "win32" or function is not os.unlink or not isinstance(error, PermissionError) or not _home.owner_path_safe(path, run):
        raise error
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise error
    path.chmod(stat.S_IWRITE)
    path.unlink()


def _start(home: Path, path: Path, account: str) -> None:
    marker = _checked_path(path, path / _supervise.STARTED)
    if marker.exists():
        raise RemoteRefusalError("already started")
    if not _checked_path(path, path / _supervise.STAGED).is_file():
        raise RemoteRefusalError("worker run is not staged")
    state, _ = worker_account(home, account)
    if state != "ok":
        raise RemoteRefusalError("account is not a stock worker account in its own folder")
    try:
        marker.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        raise RemoteRefusalError("already started") from None
    try:
        _lifetime.start_detached(
            [sys.executable, "-I", "-m", "legion.services.workers._remote", str(home), str(path), account],
            env=_supervise.environment(home),
        )
    except _lifetime.BreakawayDeniedError as error:
        _supervise.seal_failure(path, str(error))
        raise RemoteRefusalError(str(error)) from None
    except OSError:
        reason = "could not start the worker supervisor"
        _supervise.seal_failure(path, reason)
        raise RemoteRefusalError(reason) from None
    print("started")


def _stop(path: Path) -> None:
    state = _supervise.state(path)
    if state not in {"absent", "finished"}:
        _checked_path(path, path / _supervise.STOP).touch(mode=0o600, exist_ok=True)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            state = _supervise.state(path)
            if state in {"absent", "finished", "staged"} or (state == "unknown" and (path / _supervise.SUPERVISOR).exists()):
                break
            time.sleep(_supervise.POLL_SECONDS)
    print("sealed" if state == "finished" else "unknown")


def _run_verb(home: Path, path: Path, verb: str, operands: dict[str, str]) -> None:
    commit = operands.get("commit")
    if verb == "stage" and commit is not None:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            path.mkdir(mode=0o700)
        except FileExistsError:
            raise RemoteRefusalError("worker run folder already exists") from None
        try:
            _exchange_archive.unpack_input(path, sys.stdin.buffer, launch=True)
            _exchange_archive.build_repository(path, commit, stderr=subprocess.DEVNULL)
            if sys.platform == "win32":
                _exchange_archive.git(path / "repo", "config", "--local", "core.longpaths", "true", stderr=subprocess.DEVNULL)
            (path / "out").mkdir(mode=0o700)
            atomic_write_bytes(path / _supervise.STAGED, f"{commit}\n".encode("ascii"))
        except (OSError, ValueError, subprocess.CalledProcessError):
            raise RemoteRefusalError("could not stage the worker run") from None
        print("staged")
        return
    if path.exists() and not path.is_dir():
        raise RemoteRefusalError("worker run path is not a directory")
    if verb == "state":
        print(_supervise.state(path))
    elif verb == "start":
        _start(home, path, operands["account"])
    elif verb == "result":
        if _supervise.state(path) != "finished":
            raise RemoteRefusalError("worker result is not sealed")
        _supervise.write_result(path, sys.stdout.buffer)
    elif verb == "stop":
        _stop(path)
    elif verb == "progress":
        _supervise.write_progress(path, sys.stdout.buffer)
    elif not path.is_dir():
        print("skip: worker run (already done)")
    else:
        if _supervise.state(path).startswith("running "):
            raise RemoteRefusalError("the member is still running; stop it first")
        inbox = path / INBOX
        if inbox.is_dir() and not _home.is_reparse(inbox):
            inbox.chmod(0o700)
        shutil.rmtree(path, onexc=lambda function, name, error: _retry_readonly(path, function, name, error))
        print("discarded")


def main(argv: Sequence[str], *, home: Path | None = None) -> int:
    try:
        if len(argv) < 2 or not re.fullmatch(_PROTOCOL, argv[1]):
            raise RemoteRefusalError("invalid worker verb or operands")
        protocol = int(argv[1])
        if protocol != _exchange_archive.EXCHANGE_PROTOCOL:
            raise RemoteRefusalError(f"exchange protocol {protocol} expected, worker speaks {_exchange_archive.EXCHANGE_PROTOCOL}; update Legion on the side that is older.")
        verb = argv[0]
        fields = _OPERANDS.get(verb)
        if fields is None or len(argv) != len(fields) + 1 or any(not re.fullmatch(_PATTERNS[field], value) for field, value in zip(fields[1:], argv[2:], strict=True)):
            raise RemoteRefusalError("invalid worker verb or operands")
        operands = dict(zip(fields[1:], argv[2:], strict=True))
        if _lifetime.administrator():
            raise RemoteRefusalError("Legion does not run as an administrator on a worker; use a dedicated login.")
        if sys.platform not in _OS:
            raise RemoteRefusalError("this worker operating system is not supported")
        home = _home.full_path(_home.legion_home(home))
        root = _home.run_folder(home) / "remote"
        identity_file = _identity_file(root, home)
        if verb == "hello":
            print(json.dumps({"protocol": protocol, "os": _OS[sys.platform], "root": str(root), "identity": _read_identity(identity_file)}))
        elif verb == "enroll":
            print(_enroll(identity_file))
        elif operands["identity"] != _read_identity(identity_file):
            raise RemoteRefusalError("worker identity does not match")
        elif verb in _ACCOUNT_VERBS:
            return _account(home, verb, operands["account"], operands.get("tool"))
        elif verb in _RUN_VERBS:
            _run_verb(home, _checked_path(home, root / operands["token"]), verb, operands)
        else:
            raise RemoteRefusalError("worker verb is unavailable")
        return 0
    except RemoteRefusalError as error:
        print(error)
    except _launchers.StockProgramMissingError as error:
        print(f"the {error.tool} program is not installed on this worker")
    except (_accounts.AccountError, _launchers.LauncherError, _settings_io.SettingsError, OSError, ValueError):
        print("could not complete the worker request")
    return 2


if __name__ == "__main__":
    worker_home, run = map(Path, sys.argv[1:3])
    try:
        account_state, verified = worker_account(worker_home, sys.argv[3])
    except (_settings_io.SettingsError, RemoteRefusalError, OSError, ValueError):
        verified = None
        account_state = "mismatch"
    if account_state != "ok" or verified is None:
        _supervise.seal_failure(run, "account is not a stock worker account in its own folder")
    else:
        _supervise.supervise(worker_home, run, verified)
