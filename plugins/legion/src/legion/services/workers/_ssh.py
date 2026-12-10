# The one builder of every ssh call to a worker: fixed options, the effective config check, plain-word operands.

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Literal

from legion.core._run import hidden_creation_flags
from legion.core._settings_models import NAME_PATTERN, WorkerSystem

Failure = Literal["host key not trusted", "cannot connect", "legion not found", "ssh failed"]

CONNECT_SECONDS = 15
CONFIG_SECONDS = 15
# Everything after the alias is one of these words; all other data travels on stdin.
WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_WORKER = re.compile(NAME_PATTERN)
# What `ssh -G` may print for each setting once Legion's own options are applied; a setting that is absent is fine.
# The fixed options override these in the config, so only a value they cannot override is refused.
_ACCEPTED = {
    "forwardagent": ("no",),
    "forwardx11": ("no",),
    "controlmaster": ("false",),
    "controlpath": ("none",),
    "permitlocalcommand": ("no",),
    "remotecommand": ("none",),
    "updatehostkeys": ("false",),
}
# Nothing overrides these, so any value is refused. Forwardings are cleared by ClearAllForwardings.
_REFUSED_WHEN_SET = ("setenv", "sendenv", "localcommand", "localforward", "remoteforward", "dynamicforward")
_NAMES = {
    "setenv": "SetEnv",
    "sendenv": "SendEnv",
    "localcommand": "LocalCommand",
    "localforward": "LocalForward",
    "remoteforward": "RemoteForward",
    "dynamicforward": "DynamicForward",
    "forwardagent": "ForwardAgent",
    "forwardx11": "ForwardX11",
    "controlmaster": "ControlMaster",
    "controlpath": "ControlPath",
    "permitlocalcommand": "PermitLocalCommand",
    "remotecommand": "RemoteCommand",
    "updatehostkeys": "UpdateHostKeys",
}
_FIXED_OPTIONS = (
    "BatchMode=yes",
    "StrictHostKeyChecking=yes",
    "UpdateHostKeys=no",
    "ForwardAgent=no",
    "ForwardX11=no",
    "ClearAllForwardings=yes",
    "GSSAPIDelegateCredentials=no",
    "ControlMaster=no",
    "ControlPath=none",
    "PermitLocalCommand=no",
    "RemoteCommand=none",
    "RequestTTY={}",
    f"ConnectTimeout={CONNECT_SECONDS}",
    "ServerAliveInterval=15",
    "ServerAliveCountMax=4",
)
_CONNECTION_FAILED = 255
_MISSING_PROGRAM = ("not found", "not recognized")
_DEADLINE = "worker {worker} did not answer before the SSH deadline."
_PROGRAM: dict[WorkerSystem, str] = {"windows": r".local\bin\legion.exe", "linux": "~/.local/bin/legion", "macos": "~/.local/bin/legion"}
_POSIX_PROBE = r"""printf 'legion-os %s\n' "$(uname -s)"; git --version"""
_POSIX_MARKERS: dict[bytes, WorkerSystem] = {b"legion-os Linux": "linux", b"legion-os Darwin": "macos"}
_WINDOWS_MARKER = re.compile(rb"Microsoft Windows \[Version [0-9]+(?:\.[0-9]+){2,3}\]")
_GIT_MARKER = re.compile(rb"git version ([0-9][ -~]*)")
FAILURES = {
    "host key not trusted": "worker {w}: the host key is not trusted; check it yourself with ssh {w}, then run this again.",
    "cannot connect": "worker {w}: cannot connect over ssh; check Host {w} in your SSH config.",
    "legion not found": "worker {w}: Legion was not found at its worker path; run legion remote deploy {w}.",
    "ssh failed": "worker {w}: ssh failed; check Host {w} in your SSH config.",
}


def _options(terminal: str) -> list[str]:
    return [item for option in _FIXED_OPTIONS for item in ("-o", option.format(terminal))]


class WorkerError(Exception):
    pass


@dataclass(frozen=True)
class Call:
    command: list[str]
    environment: dict[str, str]


@dataclass(frozen=True)
class Reply:
    code: int
    out: bytes
    # Set when ssh or the worker's shell failed before a Legion verb answered; `out` is then not a verb reply.
    failure: Failure | None


@dataclass(frozen=True)
class SystemProbe:
    system: WorkerSystem
    git_version: str | None = None


def require_system(worker: str, system: WorkerSystem | None) -> WorkerSystem:
    if system is None:
        raise WorkerError(f"worker {worker} was set up before deploy; run legion remote deploy {worker} once.")
    return system


def environment() -> dict[str, str]:
    names = ["PATH", "HOME", "SSH_AUTH_SOCK"]
    if sys.platform == "win32":
        names += ["USERPROFILE", "SYSTEMROOT"]
    return {name: os.environ[name] for name in names if name in os.environ}


def _program(env: dict[str, str]) -> str:
    # On Windows only the OpenSSH `ssh.exe`; a batch file would run through cmd.exe.
    program = shutil.which("ssh.exe" if sys.platform == "win32" else "ssh", path=env.get("PATH"))
    if program is None:
        raise WorkerError("ssh is not installed; install the OpenSSH client first.")
    return program


def _checked_worker(worker: str) -> str:
    if not _WORKER.fullmatch(worker):
        raise WorkerError(f"worker '{worker}' is not a valid worker name.")
    return worker


def classify(code: int, stderr: bytes) -> Failure | None:
    # The text is read for its class and dropped; the caller never sees it.
    text = stderr.decode("utf-8", errors="replace").lower()
    if code == _CONNECTION_FAILED:
        return "host key not trusted" if "host key verification failed" in text or "identification has changed" in text else "cannot connect"
    if code != 0 and (text.strip() == "the system cannot find the path specified." or ("legion" in text and any(phrase in text for phrase in _MISSING_PROGRAM))):
        return "legion not found"
    return None


def _timeout(seconds: float, deadline: float | None, command: list[str]) -> float:
    if deadline is None:
        return seconds
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise subprocess.TimeoutExpired(command, 0)
    return min(seconds, remaining)


def check_config(worker: str, *, deadline: float | None = None) -> None:
    # `ssh -G` reads the effective config locally and never connects. It gets Legion's own options, so overrides are reflected.
    _checked_worker(worker)
    env = environment()
    try:
        command = [_program(env), "-G", "-T", *_options("no"), "--", worker]
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=env,
            timeout=_timeout(CONFIG_SECONDS, deadline, command),
            creationflags=hidden_creation_flags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        if deadline is not None and time.monotonic() >= deadline:
            raise WorkerError(_DEADLINE.format(worker=worker)) from None
        raise WorkerError(f"worker {worker}: ssh failed to read your SSH config.") from None
    except OSError:
        raise WorkerError(f"worker {worker}: ssh failed to read your SSH config.") from None
    if result.returncode:
        raise WorkerError(f"worker {worker}: ssh failed to read your SSH config.")
    settings: dict[str, list[str]] = {}
    for line in result.stdout.decode("utf-8", errors="replace").splitlines():
        key, _, value = line.partition(" ")
        settings.setdefault(key.lower(), []).append(value.strip().lower())
    refused = [key for key in _REFUSED_WHEN_SET if key in settings]
    refused += [key for key, accepted in _ACCEPTED.items() if any(value not in accepted for value in settings.get(key, []))]
    if refused:
        # Only the setting's name is printed, never its value.
        raise WorkerError(f"worker {worker}: your SSH config sets {_NAMES[refused[0]]} for this host; remove it for Host {worker}.")


def connect(worker: str, system: WorkerSystem | None, verb: str, *operands: str, interactive: bool = False, deadline: float | None = None) -> Call:
    # The check and the word pattern run before ssh starts; an interactive call is the same line with a terminal.
    _checked_worker(worker)
    program = _PROGRAM[require_system(worker, system)]
    words = [verb, *operands]
    for word in words:
        if not WORD.fullmatch(word):
            raise WorkerError(f"worker {worker}: refused to send an operand that is not a plain word.")
    check_config(worker, deadline=deadline)
    return _call(worker, program, "_remote", *words, interactive=interactive)


def _call(worker: str, *words: str, interactive: bool = False) -> Call:
    env = environment()
    terminal = "force" if interactive else "no"
    options = ["-t" if interactive else "-T", *_options(terminal)]
    return Call([_program(env), *options, "--", worker, *words], env)


def run(worker: str, system: WorkerSystem | None, verb: str, *operands: str, stdin: bytes = b"", timeout: float, deadline: float | None = None) -> Reply:
    call = connect(worker, system, verb, *operands, deadline=deadline)
    return _run(call, worker, stdin=stdin, timeout=timeout, deadline=deadline)


def _run(call: Call, worker: str, *, stdin: bytes = b"", timeout: float, deadline: float | None = None) -> Reply:
    try:
        result = subprocess.run(
            call.command,
            input=stdin,
            capture_output=True,
            env=call.environment,
            timeout=_timeout(timeout, deadline, call.command),
            creationflags=hidden_creation_flags(),
            check=False,
        )
    except subprocess.TimeoutExpired:
        if deadline is not None and time.monotonic() >= deadline:
            raise WorkerError(_DEADLINE.format(worker=worker)) from None
        return Reply(_CONNECTION_FAILED, b"", "ssh failed")
    except OSError:
        return Reply(_CONNECTION_FAILED, b"", "ssh failed")
    return Reply(result.returncode, result.stdout, classify(result.returncode, result.stderr))


def probe(worker: str) -> SystemProbe:
    check_config(worker)
    reply = _run(_call(worker, _POSIX_PROBE), worker, timeout=CONNECT_SECONDS)
    if reply.code == _CONNECTION_FAILED:
        raise WorkerError(FAILURES[reply.failure or "ssh failed"].format(w=worker))
    lines = reply.out.splitlines()
    for line in lines:
        if (system := _POSIX_MARKERS.get(line)) is not None:
            git = next((match[1].decode("ascii") for line in lines if (match := _GIT_MARKER.fullmatch(line))), None)
            return SystemProbe(system, git)
    reply = _run(_call(worker, "cmd", "/c", "ver"), worker, timeout=CONNECT_SECONDS)
    if reply.code == _CONNECTION_FAILED:
        raise WorkerError(FAILURES[reply.failure or "ssh failed"].format(w=worker))
    if any(_WINDOWS_MARKER.fullmatch(line) for line in reply.out.splitlines()):
        return SystemProbe("windows")
    raise WorkerError(f"worker {worker}: Legion supports Windows, Linux and macOS workers with the default SSH shell; this one answered as neither.")
