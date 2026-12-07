# Worker setup, removal and sign-in on the host. Every worker call goes through the one ssh builder and ends in one plain line.

import json
import re
import subprocess
from pathlib import Path

from pydantic import ValidationError

from legion.core import _exchange_archive, _home, _settings_io
from legion.core._generated import owner_shell_literal
from legion.core._run import display_command
from legion.core._settings_models import (
    PersonalisationSettings,
    Worker,
    placement,
    ssh_alias,
    ssh_selector,
)
from legion.services.workers import (
    UNENROLLED,
    WorkerError,
    connect,
    run,
)

PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)
STEP_SECONDS = 30
SYSTEMS = ("windows", "linux", "macos")
DIFFERENT_MACHINE = "worker {w} now reaches a different machine or login; settle its runs, then legion worker remove {selector} and set it up again."
_NOT_UNDERSTOOD = "worker {w}: the worker gave an answer this Legion does not understand."
_FAILURES = {
    "host key not trusted": "worker {w}: the host key is not trusted; check it yourself with ssh {w}, then run this again.",
    "cannot connect": "worker {w}: cannot connect over ssh; check Host {w} in your SSH config.",
    "legion not found": "worker {w}: Legion is not on the PATH of SSH sessions there; install it for this login and run this again.",
    "ssh failed": "worker {w}: ssh failed; check Host {w} in your SSH config.",
}
# The refusals the worker's entry prints, in the words it uses. Anything else is never shown, because it is the worker's text.
_REFUSALS = {
    "Legion does not run as an administrator on a worker; use a dedicated login.": "worker {w}: Legion does not run as an administrator on a worker; use a dedicated login.",
    "this worker operating system is not supported": "worker {w}: Legion workers on this operating system are not supported yet.",
    "account is not a stock worker account in its own folder": "worker {w}: the account is not a stock worker account in its own folder.",
}
_PROTOCOL_REFUSAL = re.compile(r"exchange protocol [0-9]+ expected, worker speaks [0-9]+; update Legion on the side that is older\.")
_PROGRAM_MISSING = re.compile(r"the (claude|codex) program is not installed on this worker")


class WorkerConnectionError(WorkerError):
    pass


class WorkerProgramMissingError(WorkerError):
    pass


def _refusal(worker: str, output: bytes) -> WorkerError:
    text = output.decode("utf-8", errors="replace").strip()
    if text == "worker identity does not match":
        return WorkerError(DIFFERENT_MACHINE.format(w=worker, selector=ssh_selector(worker)))
    if text in _REFUSALS:
        return WorkerError(_REFUSALS[text].format(w=worker))
    if _PROTOCOL_REFUSAL.fullmatch(text):
        return WorkerError(f"worker {worker}: {text}")
    missing = _PROGRAM_MISSING.fullmatch(text)
    if missing:
        return WorkerProgramMissingError(f"worker {worker}: the {missing[1]} program is not installed there; install it for this login first.")
    return WorkerError(f"worker {worker}: the worker refused the request.")


def ask(worker: str, verb: str, *operands: str, stdin: bytes = b"") -> bytes:
    # The reply of a verb that succeeded; every other outcome is one plain line.
    reply = run(worker, verb, PROTOCOL, *operands, stdin=stdin, timeout=STEP_SECONDS)
    if reply.failure is not None:
        message = _FAILURES[reply.failure].format(w=worker)
        if reply.failure == "legion not found":
            raise WorkerError(message)
        raise WorkerConnectionError(message)
    if reply.code:
        if verb == "account" and operands and operands[0] == UNENROLLED and reply.out.strip() == b"worker identity does not match":
            raise WorkerError(f"worker {worker}: recheck the SSH connection and enroll with legion worker setup {ssh_selector(worker)}, then retry add.")
        raise _refusal(worker, reply.out)
    return reply.out


def ask_json(worker: str, verb: str, *operands: str) -> dict[str, object]:
    try:
        answer = json.loads(ask(worker, verb, *operands))
    except ValueError:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker)) from None
    if not isinstance(answer, dict):
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    return answer


def recorded(settings: PersonalisationSettings, worker: str) -> Worker | None:
    return next((entry for entry in settings.workers or [] if entry.id == worker), None)


def require_recorded(settings: PersonalisationSettings, worker: str) -> Worker:
    entry = recorded(settings, worker)
    if entry is None:
        raise WorkerError(f"unknown worker '{worker}'; run legion worker setup {ssh_selector(worker)} first.")
    return entry


def enroll(worker: str, expected: str | None) -> str:
    identity = ask(worker, "enroll").decode("utf-8", errors="replace").strip()
    try:
        identity = Worker(id=worker, identity=identity).identity
    except ValidationError:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker)) from None
    if identity == UNENROLLED or (expected is not None and expected != identity):
        raise WorkerError(DIFFERENT_MACHINE.format(w=worker, selector=ssh_selector(worker)))
    return identity


def check_identity(settings: PersonalisationSettings, worker: str) -> str | None:
    hello = ask_json(worker, "hello")
    protocol = hello.get("protocol")
    if type(protocol) is not int:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    if protocol != _exchange_archive.EXCHANGE_PROTOCOL:
        raise WorkerError(f"worker {worker}: exchange protocol {PROTOCOL} expected, worker speaks {protocol}; update Legion on the side that is older.")
    if hello.get("os") not in SYSTEMS:
        raise WorkerError(_REFUSALS["this worker operating system is not supported"].format(w=worker))
    identity = hello.get("identity")
    entry = recorded(settings, worker)
    if entry is not None and entry.identity != identity:
        raise WorkerError(DIFFERENT_MACHINE.format(w=worker, selector=ssh_selector(worker)))
    if identity is None:
        return None
    if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{32}", identity) or identity == UNENROLLED:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    return identity


def setup(home: Path, worker: str, yes: bool) -> list[str]:
    worker = worker.removeprefix("ssh:")
    settings = _settings_io.load_or_empty(home)
    identity = check_identity(settings, worker)
    if recorded(settings, worker) is not None:
        return [f"skip: worker {worker} (already done)"]
    if not yes:
        return [f"enroll worker {worker}", f"record worker {worker}", "Nothing changed. Run again with --yes to apply."]
    identity = enroll(worker, identity)
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        entry = recorded(settings, worker)
        if entry is None:
            settings.workers = [*(settings.workers or []), Worker(id=worker, identity=identity)]
            _settings_io.save_locked(home, settings)
        elif entry.identity != identity:
            raise WorkerError(DIFFERENT_MACHINE.format(w=worker, selector=ssh_selector(worker)))
    return [f"enrolled: worker {worker}", f"wrote: worker {worker} in the settings"]


def remove(home: Path, worker: str) -> list[str]:
    worker = worker.removeprefix("ssh:")
    # Nothing changes on the worker. Its accounts go first, so no run is left without its record.
    if not _home.settings_path(home).is_file():
        return [f"skip: worker {worker} (already done)"]
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        if recorded(settings, worker) is None:
            return [f"skip: worker {worker} (already done)"]
        holding = [agent.id for agent in settings.agents if ssh_alias(agent) == worker]
        if holding:
            raise WorkerError(f"worker {worker} still has accounts: {', '.join(holding)}; remove them first.")
        settings.workers = [entry for entry in settings.workers or [] if entry.id != worker] or None
        _settings_io.save_locked(home, settings)
    return [f"removed: worker {worker} (nothing was changed on the worker)"]


def signin_command(home: Path, worker: str, account: str) -> str:
    command = "legion"
    if not _home.same_path(_home.full_path(home), Path.home()):
        command += f" --home {owner_shell_literal(str(home))}"
    return command + " " + display_command(["worker", "signin", worker, "--account", account])


def signin(home: Path, worker: str, account: str) -> int:
    settings = _settings_io.load(home)
    agent = next((candidate for candidate in settings.agents if candidate.id == account), None)
    if agent is None:
        raise WorkerError(f"unknown account '{account}'")
    if placement(agent) == "local":
        raise WorkerError(f"account {account} runs on this machine; sign in with the tool's own login.")
    alias = ssh_alias(agent)
    if alias is None:
        raise WorkerError(f"account {account} runs in a local container.")
    requested = worker.removeprefix("ssh:")
    if requested != alias or worker not in (ssh_selector(alias), f"ssh:{alias}"):
        raise WorkerError(f"account {account} runs on worker {agent.worker}, not {worker}.")
    entry = require_recorded(settings, requested)
    # The identity is checked here and again by the worker's own verb, before the account's program opens.
    state = ask_json(alias, "account", entry.identity, account)
    if state.get("state") != "ok" or state.get("tool") != agent.tool:
        raise WorkerError(f"account {account} on {worker} is not ready; run legion add {agent.tool} --id {account} --worker {worker}.")
    call = connect(alias, "signin", PROTOCOL, entry.identity, account, interactive=True)
    code = subprocess.run(call.command, env=call.environment, check=False).returncode
    if code:
        print(f"Retry: {signin_command(home, ssh_selector(alias), account)}")
    return code
