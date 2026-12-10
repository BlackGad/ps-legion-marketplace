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
    WorkerSystem,
    resolve_worker,
)
from legion.services.workers import (
    UNENROLLED,
    WorkerError,
    connect,
    run,
)
from legion.services.workers._ssh import (
    FAILURES,
    _checked_worker,
    probe,
    require_system,
)

PROTOCOL = str(_exchange_archive.EXCHANGE_PROTOCOL)
STEP_SECONDS = 30
DIFFERENT_MACHINE = "worker {w} now reaches a different machine or login; settle its runs, then legion remote remove {w} and set it up again."
_NOT_UNDERSTOOD = "worker {w}: the worker gave an answer this Legion does not understand."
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
        return WorkerError(DIFFERENT_MACHINE.format(w=worker))
    if text in _REFUSALS:
        return WorkerError(_REFUSALS[text].format(w=worker))
    if _PROTOCOL_REFUSAL.fullmatch(text):
        return WorkerError(f"worker {worker}: {text}")
    missing = _PROGRAM_MISSING.fullmatch(text)
    if missing:
        return WorkerProgramMissingError(f"worker {worker}: the {missing[1]} program is not installed there; install it for this login first.")
    return WorkerError(f"worker {worker}: the worker refused the request.")


def ask(worker: str, system: WorkerSystem | None, verb: str, *operands: str, stdin: bytes = b"") -> bytes:
    # The reply of a verb that succeeded; every other outcome is one plain line.
    reply = run(worker, system, verb, PROTOCOL, *operands, stdin=stdin, timeout=STEP_SECONDS)
    if reply.failure is not None:
        message = FAILURES[reply.failure].format(w=worker)
        if reply.failure == "legion not found":
            raise WorkerError(message)
        raise WorkerConnectionError(message)
    if reply.code:
        if verb == "account" and operands and operands[0] == UNENROLLED and reply.out.strip() == b"worker identity does not match":
            raise WorkerError(f"worker {worker}: recheck the SSH connection and enroll with legion remote setup {worker}, then retry add.")
        raise _refusal(worker, reply.out)
    return reply.out


def read_hello(output: bytes) -> dict[str, object] | None:
    for line in output.splitlines():
        try:
            answer = json.loads(line)
        except ValueError:
            continue
        if isinstance(answer, dict) and {"protocol", "os", "root", "identity", "version", "programs"} <= answer.keys():
            programs = answer["programs"]
            if isinstance(answer["version"], str) and isinstance(programs, dict) and programs.keys() == {"claude", "codex", "git"} and all(type(value) is bool for value in programs.values()):
                return answer
    return None


def ask_json(worker: str, system: WorkerSystem | None, verb: str, *operands: str) -> dict[str, object]:
    try:
        answer = json.loads(ask(worker, system, verb, *operands))
    except ValueError:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker)) from None
    if not isinstance(answer, dict):
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    return answer


def enrolled_worker(settings: PersonalisationSettings, alias: str) -> Worker | None:
    return next((entry for entry in settings.workers or () if entry.id == alias), None)


def enroll(worker: str, system: WorkerSystem, expected: str | None) -> Worker:
    identity = ask(worker, system, "enroll").decode("utf-8", errors="replace").strip()
    try:
        entry = Worker(id=worker, identity=identity, os=system)
    except ValidationError:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker)) from None
    if identity == UNENROLLED or (expected is not None and expected != identity):
        raise WorkerError(DIFFERENT_MACHINE.format(w=worker))
    return entry


def check_identity(worker: str, system: WorkerSystem, enrolled: Worker | None) -> str | None:
    hello = read_hello(ask(worker, system, "hello"))
    if hello is None:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    protocol = hello.get("protocol")
    if type(protocol) is not int:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    if protocol != _exchange_archive.EXCHANGE_PROTOCOL:
        raise WorkerError(f"worker {worker}: exchange protocol {PROTOCOL} expected, worker speaks {protocol}; update Legion on the side that is older.")
    if hello.get("os") not in ("windows", "linux", "macos"):
        raise WorkerError(_REFUSALS["this worker operating system is not supported"].format(w=worker))
    identity = hello.get("identity")
    if hello.get("os") != system or (enrolled is not None and enrolled.identity != identity):
        raise WorkerError(DIFFERENT_MACHINE.format(w=worker))
    if identity is None:
        return None
    if not isinstance(identity, str) or not re.fullmatch(r"[0-9a-f]{32}", identity) or identity == UNENROLLED:
        raise WorkerError(_NOT_UNDERSTOOD.format(w=worker))
    return identity


def setup(home: Path, worker: str, yes: bool) -> list[str]:
    settings = _settings_io.load_or_empty(home)
    enrolled = enrolled_worker(settings, worker)
    system = setup_system(worker, enrolled)
    identity = check_identity(worker, system, enrolled)
    if enrolled is not None:
        return [f"skip: worker {worker} (already done)"]
    if not yes:
        return [f"enroll worker {worker}", f"record worker {worker}", "Nothing changed. Run again with --yes to apply."]
    verified = enroll(worker, system, identity)
    with _settings_io.writer(home, require_existing=False):
        settings = _settings_io.load_or_empty(home)
        entry = enrolled_worker(settings, worker)
        if entry is None:
            settings.workers = [*(settings.workers or []), verified]
            _settings_io.save_locked(home, settings)
        elif entry != verified:
            raise WorkerError(DIFFERENT_MACHINE.format(w=worker))
    return [f"enrolled: worker {worker}", f"wrote: worker {worker} in the settings"]


def setup_system(worker: str, enrolled: Worker | None) -> WorkerSystem:
    return probe(worker).system if enrolled is None else require_system(worker, enrolled.os)


def remove(home: Path, worker: str) -> list[str]:
    _checked_worker(worker)
    # Nothing changes on the worker. Its accounts go first, so no run is left without its record.
    if not _home.settings_path(home).is_file():
        return [f"skip: worker {worker} (already done)"]
    with _settings_io.writer(home):
        settings = _settings_io.load(home)
        if enrolled_worker(settings, worker) is None:
            return [f"skip: worker {worker} (already done)"]
        holding = [agent.id for agent in settings.agents if resolve_worker(settings, agent.worker).alias == worker]
        if holding:
            raise WorkerError(f"worker {worker} still has accounts: {', '.join(holding)}; remove them first.")
        settings.workers = [entry for entry in settings.workers or [] if entry.id != worker] or None
        _settings_io.save_locked(home, settings)
    return [f"removed: worker {worker} (nothing was changed on the worker)"]


def signin_command(home: Path, account: str) -> str:
    command = "legion"
    if not _home.same_path(_home.full_path(home), Path.home()):
        command += f" --home {owner_shell_literal(str(home))}"
    return command + " " + display_command(["account", "signin", account])


def signin(home: Path, account: str) -> int:
    settings = _settings_io.load(home)
    agent = next((candidate for candidate in settings.agents if candidate.id == account), None)
    if agent is None:
        raise WorkerError(f"unknown account '{account}'")
    binding = resolve_worker(settings, agent.worker)
    if binding.kind == "local":
        raise WorkerError(f"account {account} runs on this machine; sign in with the tool's own login.")
    alias, identity = binding.alias, binding.identity
    if alias is None or identity is None:
        raise WorkerError(f"account {account} runs in a local container.")
    # The identity is checked here and again by the worker's own verb, before the account's program opens.
    state = ask_json(alias, binding.system, "account", identity, account)
    if state.get("state") != "ok" or state.get("tool") != agent.tool:
        raise WorkerError(f"account {account} on {alias} is not ready; run legion account add {agent.tool} {account} --remote {alias}.")
    call = connect(alias, binding.system, "signin", PROTOCOL, identity, account, interactive=True)
    code = subprocess.run(call.command, env=call.environment, check=False).returncode
    if code:
        print(f"Retry: {signin_command(home, account)}")
    return code
