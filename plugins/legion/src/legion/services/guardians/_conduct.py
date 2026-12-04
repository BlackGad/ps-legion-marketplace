import io
import os
import re
import shlex
import subprocess
import sys
import time
from contextlib import redirect_stderr, redirect_stdout, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

import psutil
from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field

from legion.core import (
    _guardian_state,
    _home,
    _process,
    _run,
    _settings_io,
    _stop_event,
)
from legion.core._launch_record import LAUNCH_ID
from legion.core._settings_models import NAME_PATTERN, Agent, PersonalisationSettings
from legion.services.accounts import _launchers
from legion.services.accounts._accounts import get_tool
from legion.services.channels import _channel, _overseer, _telegram
from legion.services.guardians import _transfer
from legion.services.repository import _lease, _repository

Name = Annotated[str, Field(pattern=f"^{NAME_PATTERN}$")]
# These characters have shell or provider-rule syntax even when they are inside an argv value.
UNSAFE_OPERAND = re.compile(r"""[\x00-\x1f\x7f'"&,|;<>`$%!*?(){}\[\]]""")
BRIEF_JSON = re.compile(r"^```json[ \t]*\n(.*?)^```[ \t]*$", re.MULTILINE | re.DOTALL)
SENDERS = {"telegram": _telegram.send}


class ConductError(Exception):
    pass


class DeliveryError(ConductError):
    def __init__(self, lines: list[str]) -> None:
        super().__init__("channel delivery failed")
        self.lines = lines


@dataclass(frozen=True)
class Operation:
    kind: Literal["move", "give"]
    subject: str
    source: str
    destination: str

    def arguments(self, *, reverse: bool = False) -> list[str]:
        left, right = (self.destination, self.source) if reverse else (self.source, self.destination)
        subject = [self.subject] if self.kind == "move" else ["--channel", self.subject]
        return [*subject, "--from", left, "--to", right]


class _BriefFields(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class _Wake(_BriefFields):
    repo: str
    account: Name


class _Initiator(_Wake):
    guardian: Name
    launch_id: Annotated[str, Field(pattern=r"^[0-9a-f]{32}$")]


class _Binding(_BriefFields):
    id: Name
    kind: Name
    target: str
    farewell: str


class _Approval(_BriefFields):
    operation: Literal["move", "give"]
    guardian: Name | None = None
    channel: Name | None = None
    source: str = Field(alias="from")
    destination: str = Field(alias="to")
    initiator: _Initiator
    channels: list[_Binding]
    wake: _Wake
    restore: _Wake


@dataclass(frozen=True)
class Brief:
    path: Path
    operation: Operation
    initiator: _Initiator
    channels: tuple[_Binding, ...]
    wake: _Wake
    restore: _Wake

    @property
    def folder(self) -> Path:
        return self.path.parent

    @property
    def report(self) -> Path:
        return self.folder / "report.md"

    @property
    def giver(self) -> str:
        return self.operation.subject if self.operation.kind == "move" else self.operation.source


def _safe_operand(value: str) -> None:
    if not value or UNSAFE_OPERAND.search(value):
        raise ConductError("transfer operands contain unsupported characters")


def _safe_path(path: Path, home: Path) -> None:
    if not _home.owner_path_safe(path, home):
        raise ConductError(_home.link_refusal(path))


def _repo(value: str) -> Path:
    _safe_operand(value)
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ConductError("use absolute repository paths in the transfer brief")
    return _home.resolve_directory(path)


def _same_repo(left: str, right: str) -> bool:
    return _home.same_path(_repo(left), _repo(right))


def read_brief(home: Path, path: Path) -> Brief:
    _safe_operand(str(path))
    root = _home.full_path(home / ".legion/temp/transfers")
    if ".." in path.parts:
        raise ConductError("use brief.md from a transfer folder under .legion/temp/transfers")
    path = _home.full_path(path)
    _safe_operand(str(path))
    if path.name != "brief.md" or not _home.same_path(path.parent.parent, root):
        raise ConductError("use brief.md from a transfer folder under .legion/temp/transfers")
    _safe_path(path, home)
    try:
        blocks = BRIEF_JSON.findall(path.read_text(encoding="utf-8"))
        if len(blocks) != 1:
            raise ValueError("expected one JSON block")
        approved = _Approval.model_validate_json(blocks[0])
    except (OSError, ValueError):
        raise ConductError("the transfer brief cannot be read or is invalid") from None
    initiator = approved.initiator
    if not _same_repo(initiator.repo, approved.restore.repo):
        raise ConductError("the restore launch must use the initiating repository")
    _repo(approved.wake.repo)
    if approved.operation == "move":
        if approved.guardian != initiator.guardian or approved.channel is not None:
            raise ConductError("the approved move must name the initiating Guardian")
        if not _same_repo(approved.source, initiator.repo) or not _same_repo(approved.destination, approved.wake.repo):
            raise ConductError("the approved move must match the initiator and wake repositories")
        subject = initiator.guardian
    else:
        if approved.channel is None or approved.guardian is not None or not all(re.fullmatch(NAME_PATTERN, value) for value in (approved.source, approved.destination)):
            raise ConductError("the approved give must name a channel, giver and recipient")
        if initiator.guardian not in (approved.source, approved.destination) or not _same_repo(initiator.repo, approved.wake.repo):
            raise ConductError("the approved give must wake its initiator in the same repository")
        if [row.id for row in approved.channels] != [approved.channel]:
            raise ConductError("the approved give must name its one channel binding")
        subject = approved.channel
    if len({row.id for row in approved.channels}) != len(approved.channels):
        raise ConductError("the transfer brief names a channel twice")
    for row in approved.channels:
        if not row.target.strip() or any(char in row.target for char in "\r\n\0") or not row.farewell.strip() or "\0" in row.farewell:
            raise ConductError(f"channel {row.id} needs a target and farewell text")
    operation = Operation(approved.operation, subject, approved.source, approved.destination)
    brief = Brief(path, operation, initiator, tuple(approved.channels), approved.wake, approved.restore)
    _safe_path(brief.report, home)
    return brief


def _require_operation(brief: Brief, operation: Operation) -> None:
    approved = brief.operation
    if operation.kind == approved.kind == "move" and operation.subject == approved.subject:
        if _same_repo(operation.source, approved.source) and _same_repo(operation.destination, approved.destination):
            return
    elif operation == approved:
        return
    raise ConductError("the requested transfer does not match the approved brief")


def _require_initiator(home: Path, initiator: _Initiator) -> None:
    repo = _repo(initiator.repo)
    lease = _lease.state(repo).lease
    if os.environ.get(LAUNCH_ID) != initiator.launch_id or _run.is_member(os.environ) or lease is None or (lease.account, lease.launch_id) != (initiator.account, initiator.launch_id):
        raise ConductError("run conduct from the approved initiating lease holder")
    launches = [lines for _, lines in _stop_event.registrations(home) if lines[4] == initiator.guardian]
    if len(launches) != 1:
        raise ConductError(f"{initiator.guardian} must have exactly one live launch; check legion status")
    _, tool, account, launch_id, _, registered_repo = launches[0]
    if (tool, account, launch_id) != (lease.tool, initiator.account, initiator.launch_id) or not _same_repo(registered_repo, initiator.repo):
        raise ConductError("the initiating launch has changed; check legion status")


def _binding_matches(settings: PersonalisationSettings, binding: _Binding, owner: str | None) -> bool:
    return any((row.id, row.kind, row.target) == (binding.id, binding.kind, binding.target) and (owner is None or row.guardian == owner) for row in settings.channels)


def _require_bindings(settings: PersonalisationSettings, brief: Brief, *, completed: bool = False) -> None:
    owner = brief.operation.destination if completed and brief.operation.kind == "give" else brief.giver
    for binding in brief.channels:
        if not _binding_matches(settings, binding, owner):
            raise ConductError(f"channel {binding.id} binding changed; check the approval")
    if brief.operation.kind == "move" and {row.id for row in settings.channels if row.guardian == brief.giver} != {row.id for row in brief.channels}:
        raise ConductError(f"channels for {brief.giver} changed; check the approval")


def _require_wake(home: Path, settings: PersonalisationSettings, guardian: str, wake: _Wake) -> None:
    repo = _repo(wake.repo)
    project = repo / _repository.PROJECT_FILE
    _safe_path(project, repo)
    if not project.is_file():
        raise ConductError(f"{repo} is not set up; run legion in that repository")
    launch = _overseer.fresh_launch(repo, home, settings, guardian, wake.account, report=None)
    if not _overseer.reachable(repo, launch):
        raise ConductError(_overseer.unreachable_message(repo, launch))


def _preflight_locked(home: Path, brief: Brief, account: str, operation: Operation) -> tuple[list[str], Agent | None]:
    _guardian_state.require_no_update(home)
    _require_operation(brief, operation)
    initiator = brief.initiator
    _require_initiator(home, initiator)
    approved = brief.operation
    if approved.kind == "move":
        lines = _transfer.check_move(home, approved.subject, _repo(approved.source), _repo(approved.destination), allow_launch=initiator.launch_id)
    else:
        lines = _transfer.check_give(home, approved.subject, approved.source, approved.destination, allow_launch=initiator.launch_id)
    settings = _settings_io.load(home)
    completed = lines[0].startswith("skip:")
    _require_bindings(settings, brief, completed=completed)
    if completed:
        return lines, None
    assigned = _repository.read_assignment(_repo(initiator.repo))
    if assigned.unreadable or assigned.guardian != initiator.guardian:
        raise ConductError("the initiating Guardian assignment changed; check the approval")
    _require_senders(brief.channels)
    selected = _channel.require_agent(settings, account)
    _launchers.target(selected, get_tool(selected.tool), home)
    _require_wake(home, settings, initiator.guardian, brief.restore)
    if approved.kind == "give":
        forward = settings.model_copy(deep=True)
        for row in forward.channels:
            if row.id == approved.subject:
                row.guardian = approved.destination
    else:
        forward = settings
    _require_wake(home, forward, initiator.guardian, brief.wake)
    return lines, selected


def preflight(home: Path, brief: Brief, account: str, operation: Operation) -> list[str]:
    _guardian_state.require_no_update(home)
    with FileLock(_home.guardians_lock(home)):
        lines, _ = _preflight_locked(home, brief, account, operation)
    return lines


def _commands(brief: Brief) -> dict[str, str]:
    prefix = ["legion", "guardian"]
    operation = brief.operation
    guardian = brief.initiator.guardian
    forward = [*prefix, "transfer", *operation.arguments()]
    reverse = [*prefix, "transfer", *operation.arguments(reverse=True)]
    wake = [*prefix, "wake", guardian]
    report = ["--report", str(brief.report)]
    notify = [*prefix, "notify", str(brief.path)]
    commands = {
        "farewell": [*notify, "farewell"],
        "sleep": [*prefix, "sleep", guardian, "--launch-id", brief.initiator.launch_id],
        "forward": forward,
        "wake": [*wake, brief.wake.repo, "--account", brief.wake.account, *report],
        "status": ["legion", "status"],
        "check_forward": [*forward, "--check"],
        "check_reverse": [*reverse, "--check"],
        "reverse": reverse,
        "restore": [*wake, brief.restore.repo, "--account", brief.restore.account, *report],
        "report": [*notify, "report"],
    }
    return {name: shlex.join(argv) for name, argv in commands.items()}


def _render_task(brief: Brief) -> str:
    commands = _commands(brief)
    fence = "```"
    return f"""This is a conductor task. It replaces the routine member flow: write no code, tests or commits, read only this folder, and write only report.md.

Read brief.md. Use only the commands below with their exact operands, one command at a time. Use no MCP, channel plugins or receivers.
Never kill a process, install anything, edit settings or channel files, delete folders, or access secrets.

## Cutover

1. Send the approved farewell. Record the outcome for every channel. If the command fails or delivery is unconfirmed, stop the cutover before sleep and finish the report.
   Never automatically resend an ambiguous farewell.

{fence}sh
{commands["farewell"]}
{fence}

2. Sleep only the approved initiating launch. If sleep refuses or fails, inspect state before doing anything else.

{fence}sh
{commands["sleep"]}
{fence}

3. Apply the approved transfer. If it refuses or fails, follow Recovery.

{fence}sh
{commands["forward"]}
{fence}

4. Publish the transfer result to report.md before waking the initiator. Start the file with a plain summary line that wake can read.
   Make `## Result` the first section and put the owner-facing outcome on its first line, at most 3500 characters. Keep the next result lines short. Use `## Details` for evidence.
5. Wake only the initiator in the approved repository.

{fence}sh
{commands["wake"]}
{fence}

Append the wake outcome to the result after wake returns. If wake fails, follow Recovery and record the final outcome.

## Recovery

Inspect awake states with status, then run the forward and reverse checks from this folder. The checks use the named repositories or Guardians directly.
Together their outcomes distinguish a pending, completed or partially applied transfer when the participants are asleep and the checks succeed.

{fence}sh
{commands["status"]}
{commands["check_forward"]}
{commands["check_reverse"]}
{fence}

- For a refusal that changed nothing, retry once only after inspecting state and confirming that the exact command is now safe. Stop if the refusal repeats.
- When both repositories still hold the Guardian after an interrupted move, both checks can be ready.
  If the approved move can safely finish with the participants asleep and the bindings still match, use the same forward command to finish the partial move.
- Reverse only a confirmed mutation, with all participants asleep and independent evidence that the approved bindings still match. The checks alone do not verify chat targets.
  If the state or bindings are uncertain, record the next command for the overseer. Never stop an unexpected launch for rollback.

{fence}sh
{commands["reverse"]}
{fence}

- When the original assignment is safe and the initiator is confirmed asleep, publish the recovery result and use the restore wake. Apply the same report ordering as for the forward wake.
  When a launch timed out without confirming a lease, establish its state before any rollback or further wake.

{fence}sh
{commands["restore"]}
{fence}

Record actual assignments or channel ownership, awake states, the refusal, and the exact recovery command. Name anything you could not confirm.
A dispatched brief cannot be dispatched again. If conduct says `skip: conductor dispatch (already done)` and a new dispatch is needed,
the overseer must make a new brief after checking the state and approval.

## Finish

Write the final `## Result` before sending it to the approved chats whose bindings still match. Record per-channel delivery results in `## Details`.
If delivery fails, preserve the report and include the failure in the console result. Finish on the conductor console with the actual outcome and any recovery still needed.

{fence}sh
{commands["report"]}
{fence}
"""


def conductor_command(home: Path, agent: Agent, brief: Brief, task: Path) -> tuple[list[str], dict[str, str]]:
    prompt = "Read task.md in the working directory and follow the approved Guardian transfer instructions."
    permitted = dict.fromkeys(_commands(brief).values())
    if agent.tool == "claude":
        rules = [*(f"Bash({command})" for command in permitted), "Read(./**)", "Write(./report.md)"]
        args = [
            "-p",
            prompt,
            "--restricted",
            "--safe-mode",
            "--strict-mcp-config",
            "--tools",
            "Bash,Read,Write",
            "--permission-mode",
            "dontAsk",
            "--permission-prompts",
            "none",
            "--allowedTools",
            *rules,
        ]
    elif agent.tool == "codex":
        # Foundry's provider and authentication command live in the account config.
        config = ["--ignore-user-config"] if agent.provider is None else []
        args = ["exec", "--dangerously-bypass-approvals-and-sandbox", *config, "--cd", str(brief.folder), "--skip-git-repo-check", prompt]
    elif agent.tool == "copilot":
        rules = [word for command in permitted for word in ("--allow-tool", f"shell({command})")]
        args = ["-C", str(brief.folder), "-p", prompt, "-s", "--disable-builtin-mcps", "--no-custom-instructions", *rules, "--allow-tool", f"write({brief.report.as_posix()})"]
    else:
        args = [prompt]
    command = [sys.executable, "-m", "legion.cli", "--home", str(home), "run", "--account", agent.id, "--", *args]
    environment = _run.launch_environment()
    for key in (LAUNCH_ID, "CODEX_THREAD_ID"):
        environment.pop(key, None)
    environment.update(LEGION_ROLE="member", LEGION_TASK=str(task))
    return command, environment


def _ready(home: Path, child: psutil.Process, agent: Agent) -> bool:
    try:
        candidates = [child, *child.children()]
    except psutil.NoSuchProcess:
        return False
    for process in candidates:
        path = _home.run_folder(home) / f"{process.pid}.pid"
        _safe_path(path, home)
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
            if lines == [str(process.pid), agent.tool, agent.id, "member"] and process.create_time() <= path.stat().st_mtime and _stop_event.still_running(process):
                return True
        except (FileNotFoundError, psutil.NoSuchProcess):
            continue
    return False


def _dispatch(home: Path, agent: Agent, brief: Brief, task: Path) -> None:
    log = brief.folder / "conductor.log"
    _safe_path(log, home)
    command, environment = conductor_command(home, agent, brief, task)
    windows = sys.platform == "win32"
    window = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=7) if windows else None
    flags = subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_BREAKAWAY_FROM_JOB if windows else 0
    process = None
    identity = None
    try:
        with log.open("w", encoding="utf-8") as output:
            process = subprocess.Popen(
                command,
                cwd=brief.folder,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=not windows,
                startupinfo=window,
                creationflags=flags,
            )
        identity = psutil.Process(process.pid)
        deadline = time.monotonic() + _stop_event.WAIT_SECONDS
        while process.poll() is None and time.monotonic() < deadline:
            if _ready(home, identity, agent):
                return
            time.sleep(0.05)
    except (OSError, psutil.Error, ConductError):
        pass
    if identity is not None:
        with suppress(psutil.Error, OSError):
            _process.end_tree(identity)
    if process is not None:
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=1)
    lines: list[str] = []
    with suppress(OSError):
        if _home.owner_path_safe(log, home):
            lines = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    message = "the conductor did not start; nothing changed"
    if lines:
        message += f" ({lines[-1]})"
    raise ConductError(message)


def conduct(home: Path, brief_path: Path, account: str, operation: Operation, *, check: bool) -> list[str]:
    _guardian_state.require_no_update(home)
    brief = read_brief(home, brief_path)
    if check:
        return preflight(home, brief, account, operation)
    task = brief.folder / "task.md"
    with FileLock(_home.guardians_lock(home)):
        lines, selected = _preflight_locked(home, brief, account, operation)
        if selected is None:
            return lines
        _safe_path(task, home)
        try:
            output = task.open("x", encoding="utf-8")
        except FileExistsError:
            return ["skip: conductor dispatch (already done)"]
        try:
            with output:
                output.write(_render_task(brief))
        except OSError:
            task.unlink(missing_ok=True)
            raise
    try:
        _dispatch(home, selected, brief, task)
    except (ConductError, OSError):
        task.unlink(missing_ok=True)
        raise
    return [f"conducting: {operation.kind} (report {brief.report})"]


def _require_senders(channels: tuple[_Binding, ...]) -> None:
    for binding in channels:
        if binding.kind not in SENDERS:
            raise ConductError(f"channel kind {binding.kind} cannot send; nothing sent")


def _send(home: Path, binding: _Binding, text: str) -> str:
    ids, errors = io.StringIO(), io.StringIO()
    with redirect_stdout(ids), redirect_stderr(errors):
        code = SENDERS[binding.kind](binding.id, binding.target, text, "text", None, [], home=home)
    messages = ids.getvalue().split()
    if code or not messages or not all(message.isdecimal() for message in messages):
        detail = " ".join(errors.getvalue().split()).removeprefix("telegram: ")
        raise ConductError(detail or "delivery was not confirmed")
    return ", ".join(messages)


def _result(report: Path) -> str:
    lines = report.read_text(encoding="utf-8").splitlines()
    if "## Result" not in lines:
        raise ConductError("report.md has no Result section")
    result: list[str] = []
    length = 0
    for line in lines[lines.index("## Result") + 1 :]:
        if line.startswith(("# ", "## ")) or length + len(line) > 3500:
            break
        result.append(line)
        length += len(line) + 1
    text = "\n".join(result).strip()
    if not text:
        raise ConductError("report.md has no sendable result")
    return text


def _attempt(home: Path, brief: Brief, channel: str) -> Path:
    path = brief.folder / f"farewell-{channel}.attempt"
    _safe_path(path, home)
    if path.exists():
        raise ConductError(f"farewell on channel {channel} was already attempted; check the chat and the report")
    return path


def notify(home: Path, brief_path: Path, what: Literal["farewell", "report"]) -> list[str]:
    _guardian_state.require_no_update(home)
    brief = read_brief(home, brief_path)
    lines: list[str] = []
    failed = False
    farewell = what == "farewell"
    owner = brief.giver if farewell else None
    with FileLock(_home.guardians_lock(home)):
        _guardian_state.require_no_update(home)
        settings = _settings_io.load(home)
        if farewell:
            _require_bindings(settings, brief)
            for binding in brief.channels:
                _attempt(home, brief, binding.id)
        channels = tuple(binding for binding in brief.channels if _binding_matches(settings, binding, owner))
        _require_senders(channels)
        if not farewell:
            _safe_path(brief.report, home)
        result = "" if farewell or not channels else _result(brief.report)
        for binding in brief.channels:
            # Reload for each send so an edit during a previous delivery cannot redirect this one.
            try:
                matches = _binding_matches(_settings_io.load(home), binding, owner)
            except _settings_io.SettingsError as error:
                lines.append(f"failed: {what} on channel {binding.id}: {' '.join(str(error).split())}")
                failed = True
                break
            if not matches:
                if farewell:
                    lines.append(f"failed: farewell on channel {binding.id}: binding changed")
                    failed = True
                    break
                lines.append(f"skipped: channel {binding.id} (binding changed)")
                continue
            if binding not in channels:
                lines.append(f"skipped: channel {binding.id} (binding changed)")
                continue
            try:
                if farewell:
                    attempt = _attempt(home, brief, binding.id)
                    with attempt.open("x", encoding="utf-8") as output:
                        messages = _send(home, binding, binding.farewell)
                        output.write(messages + "\n")
                else:
                    messages = _send(home, binding, result)
                lines.append(f"sent: {what} on channel {binding.id} (message {messages})")
            except (ConductError, OSError) as error:
                lines.append(f"failed: {what} on channel {binding.id}: {' '.join(str(error).split())}")
                failed = True
                if farewell:
                    # Stop at the first unconfirmed farewell so the Guardian says goodbye in one chat at most.
                    break
    if failed:
        raise DeliveryError(lines)
    return lines
