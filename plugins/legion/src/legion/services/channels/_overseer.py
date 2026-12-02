# Account choice, saved launches and interactive overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

import base64
import fnmatch
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Callable
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import Optional

import click
import psutil
from filelock import FileLock
from pydantic import BaseModel, Field, TypeAdapter

from legion.services.channels import _bridge, _channel
from legion.services.repository import _lease, _repository
from legion.core import (
    _home,
    _process,
    _run,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._atomic_write import atomic_write_bytes
from legion.core._lease_record import Lease
from legion.services.accounts import _launchers
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launch import run_account
from legion.core._settings_models import Agent, PersonalisationSettings

WINDOWS = sys.platform == "win32"
SETUP_QUESTION = "This repository is not set up. Set it up (private)? [Y/n]"
PARENT_VARIABLES = ("NO_COLOR", "TERM", "CLAUDECODE", "CLAUDE_CODE_*", "LEGION_ROLE", "LEGION_TASK", "TELEGRAM_STATE_DIR", "TELEGRAM_BOT_TOKEN")
CONVERSATION_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
HANDOFF = Path(".legion/state/handoff.md")
RESULT = Path(".legion/temp/self-update.log")
PROJECT = Path(".legion/configuration/project.json")


class OverseerError(Exception):
    pass


class LastLaunch(BaseModel):
    account: str
    guardian: str = ""
    launch_id: str = ""
    channels: list[str] = Field(default_factory=list)
    arguments: list[str] = Field(default_factory=list)
    session: str = ""
    previous_sessions: dict[str, str] = Field(default_factory=dict)


# The account starts through legion's own account launch, in this terminal or in a new Terminal tab.
class Launch(BaseModel):
    account: str
    home: str
    arguments: list[str]
    guardian: str
    choose_guardian: bool = False
    profile: str | None = None
    saved: LastLaunch | None = None
    environment: dict[str, str] = Field(default_factory=dict)
    remove: list[str] = Field(default_factory=list)
    bridge: list[str] = Field(default_factory=list)
    bot_folder: Optional[str] = None
    launch_id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[0-9a-f]{32}$")


_HISTORY = TypeAdapter(dict[str, LastLaunch])


def interactive() -> bool:
    return sys.stdin.isatty()


def repo_key(repo: Path) -> str:
    return os.path.normcase(str(_home.resolve_directory(repo)))


def _history_file(home: Path) -> Path:
    return home / ".legion/state/overseer-launches.json"


def _history(home: Path) -> dict[str, LastLaunch]:
    path = _history_file(home)
    return _HISTORY.validate_json(_validate.read_text(path)) if path.exists() else {}


def load_last(repo: Path, home: Path) -> Optional[LastLaunch]:
    return _history(home).get(repo_key(repo))


def save_last(repo: Path, home: Path, last: LastLaunch, *, only_if_current: bool = False) -> None:
    path = _history_file(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    key = repo_key(repo)
    with FileLock(path.with_suffix(".lock")):
        saved = _history(home)
        current = saved.get(key)
        if only_if_current and (current is None or current.launch_id != last.launch_id):
            return
        saved[key] = last
        atomic_write_bytes(path, _HISTORY.dump_json(saved, indent=2) + b"\n", keep_mode=False)


def _select(settings: PersonalisationSettings, account: Optional[str], tool: Optional[str], channels: tuple[str, ...], last: Optional[str]) -> Agent:
    if account:
        selected = _channel.require_agent(settings, account)
        if tool and selected.tool != tool:
            raise OverseerError(f"account '{account}' is a {selected.tool} account, not {tool}")
        return selected
    eligible = [agent for agent in settings.agents if not tool or agent.tool == tool]
    for channel in channels:
        bound = _channel.binding(settings, channel).accounts
        eligible = [agent for agent in eligible if agent.id in bound]
    if not settings.agents:
        raise OverseerError("No accounts yet. Add one: legion add claude")
    if not eligible:
        raise OverseerError("no account fits; run legion setup first")
    if len(eligible) == 1:
        return eligible[0]
    if not interactive():
        raise OverseerError("Choose an account: --account " + " | ".join(agent.id for agent in eligible))
    for number, agent in enumerate(eligible, 1):
        line = f"{number}) {agent.id} ({agent.tool})"
        bound = [channel.id for channel in settings.channels if agent.id in channel.accounts]
        if bound:
            line += " channels: " + ", ".join(bound)
        if agent.id == last:
            line += " (last)"
        click.echo(line)
    while True:
        number = click.prompt("Which account leads?", type=int)
        if 1 <= number <= len(eligible):
            return eligible[number - 1]


def _default_channel(settings: PersonalisationSettings, agent: Agent) -> tuple[str, ...]:
    fitting = [channel.id for channel in settings.channels if agent.id in channel.accounts and agent.tool in _channel._descriptor(channel.kind).launch]
    return (fitting[0],) if len(fitting) == 1 else ()


def _session(saved_session: str, agent: Agent, home: Path) -> tuple[str, bool]:
    if agent.tool in ("codex", "copilot") and CONVERSATION_ID.fullmatch(saved_session):
        return saved_session, True
    if agent.tool != "claude":
        return "", False
    projects = _home.home_path(agent.config_dir, home) / "projects"
    # Compare names rather than interpolating the session into a wildcard pattern.
    if saved_session and projects.is_dir() and any((folder / f"{saved_session}.jsonl").is_file() for folder in projects.iterdir()):
        return saved_session, True
    return str(uuid.uuid4()), False


def _resume_arguments(tool: str, session: str) -> list[str]:
    if tool == "claude":
        return ["--resume", session]
    if tool == "copilot":
        return [f"--resume={session}"]
    return ["resume", session]


def _launch(settings: PersonalisationSettings, agent: Agent, channels: tuple[str, ...], arguments: tuple[str, ...], session: str, resume: bool, repo: Path, home: Path, *, guardian: str) -> Launch:
    tool = get_tool(agent.tool)
    full_home = str(_home.full_path(home))
    launch = Launch(account=agent.id, home=full_home, arguments=[], guardian=guardian, environment={"LEGION_HOME": full_home})
    bindings = [_channel.binding(settings, channel) for channel in channels]
    if bindings and not set.intersection(*(set(binding.accounts) for binding in bindings)):
        raise OverseerError("selected channels cannot share one launch")
    kinds: set[str] = set()
    stateful: list[str] = []
    channel_args: list[str] = []
    for binding in bindings:
        descriptor = _channel._descriptor(binding.kind)
        if agent.tool not in descriptor.launch:
            raise OverseerError(f"channel '{binding.id}' does not support tool '{agent.tool}'")
        if agent.id not in binding.accounts:
            raise OverseerError(f"account '{agent.id}' is not bound to channel '{binding.id}'")
        _channel._bindable_agent(settings, agent.id, descriptor)
        if binding.kind not in kinds:
            channel_args.extend(descriptor.launch[agent.tool])
            kinds.add(binding.kind)
        state = (descriptor.state or {}).get(agent.tool)
        if state is None:
            continue
        if binding.id not in stateful:
            stateful.append(binding.id)
        if len(stateful) > 1:
            raise OverseerError(f"A session can use only one {binding.kind} channel (one bot folder per session); asked for: {', '.join(stateful)}")
        folder = home / ".legion" / state.folder / binding.id
        if not (folder / state.token_file).is_file():
            click.echo(_channel.bot_folder_line(binding.id, False, state.setup), err=True)
        launch.environment[state.variable] = str(folder)
        launch.remove.extend(name for name in state.remove if name not in launch.remove)
        if agent.tool == "codex" and binding.kind == "telegram":
            launch.bot_folder = str(folder)
            launch.bridge = [sys.executable, "-m", "legion.cli", "--home", str(home), "telegram", "bridge", "--channel", binding.id, "--repo", str(repo)]
    if resume:
        launch.arguments.extend(_resume_arguments(agent.tool, session))
    elif agent.tool == "claude" and session:
        launch.arguments.extend(["--session-id", session])
    launch.arguments.extend([*arguments, *channel_args, *tool.overseer_args])
    if agent.tool == "claude" and "--channels" in launch.arguments:
        launch.arguments.append("--")
    launch.arguments.append("continue as the overseer")
    return launch


def _environment(launch: Launch) -> dict[str, str]:
    patterns = (*PARENT_VARIABLES, *launch.remove)
    environment = {name: value for name, value in _run.launch_environment().items() if not any(fnmatch.fnmatchcase(name.upper(), pattern.upper()) for pattern in patterns)}
    return environment | launch.environment


def start_bridge(launch: Launch, repo: Path) -> Optional[subprocess.Popen[bytes]]:
    if not launch.bridge or launch.bot_folder is None:
        return None
    folder = Path(launch.bot_folder)
    with (folder / "bridge.log").open("ab") as output, (folder / "bridge.err").open("ab") as error:
        # Inherit the tab's console so closing it also ends the bridge, even without parent cleanup.
        return subprocess.Popen(launch.bridge, cwd=repo, env=_environment(launch), stdin=subprocess.DEVNULL, stdout=output, stderr=error)


def stop_bridge(process: Optional[subprocess.Popen[bytes]], folder: Path) -> None:
    if process is None:
        return
    # Direct Python bridge has no uv parent or descendants; kill only the process this launch started.
    try:
        process.kill()
        process.wait(timeout=5)
    except ProcessLookupError:
        pass
    _bridge.release_pid_file(folder / "bridge.pid", process.pid)


def _missing_guardian(repo: Path) -> OverseerError:
    return OverseerError(f"no Guardian is assigned to {repo}; run legion in a terminal or pass --guardian <id>")


def _ask_guardian(home: Path) -> tuple[str, str | None]:
    folder = _home.guardians_folder(home)
    guardians = []
    if folder.is_dir():
        for entry in sorted(folder.iterdir()):
            try:
                profile = _home.guardian_profile(home, entry.name)
            except ValueError:
                continue
            if profile.is_file():
                guardians.append(entry.name)
    if guardians:
        for number, guardian in enumerate(guardians, 1):
            click.echo(f"{number}) {guardian}")
        create = len(guardians) + 1
        click.echo(f"{create}) Create a new Guardian")
        choice = click.prompt("Assign an existing Guardian to this repository, or create a new one?", type=click.IntRange(1, create))
        if choice != create:
            return guardians[choice - 1], None
    guardian = click.prompt("Guardian id").strip()
    _home.check_guardian_id(guardian)
    name = click.prompt("Display name", default="", show_default=False).strip()
    if not name:
        raise OverseerError("Display name cannot be blank")
    tone = click.prompt("Persona and tone (one line)", default="", show_default=False).strip()
    if not tone:
        raise OverseerError("Persona and tone cannot be blank")
    return guardian, f"# {name}\n\n## Persona and tone\n{tone}\n"


def _check_admission(repo: Path, home: Path, guardian: str | None, *, choose: bool = False, creating: bool = False) -> tuple[str, bool]:
    assigned = None
    if guardian is None:
        assigned = _repository.read_guardian(repo, home)
        if assigned is None:
            raise _missing_guardian(repo)
        guardian = assigned
    profile = _home.guardian_profile(home, guardian)
    key = repo_key(repo)
    awake = dict(_stop_event.awake_guardians(home))
    if guardian in awake:
        raise OverseerError(f"{guardian} is awake in {awake[guardian]}; close that session first")
    for other, repository in awake.items():
        if repository == key:
            raise OverseerError(f"{other} is awake in this repository; close that session first")
    if assigned is None:
        assigned = _repository.read_guardian(repo, home)
    if assigned is not None and assigned != guardian:
        raise OverseerError(f"this repository belongs to {assigned}; delete .legion/guardian to choose again")
    if assigned is None and not (choose or creating):
        raise _missing_guardian(repo)
    if creating and profile.parent.exists():
        raise OverseerError(f"{guardian} already exists; run legion again")
    if not creating and not profile.is_file():
        raise OverseerError(f"Guardian {guardian} does not exist")
    return guardian, assigned is None


def _save_codex_thread(repo: Path, home: Path, launch: Launch) -> None:
    saved = launch.saved or load_last(repo, home)
    if saved is None or saved.launch_id != launch.launch_id:
        return
    lease = _lease.state(repo).lease
    thread = ""
    if lease is not None and (lease.launch_id, lease.tool, lease.account) == (launch.launch_id, "codex", launch.account):
        thread = lease.session or ""
    if not CONVERSATION_ID.fullmatch(thread):
        thread = ""
    if saved.session != thread:
        save_last(repo, home, saved.model_copy(update={"session": thread}), only_if_current=True)


def start_launch(repo: Path, launch: Launch, *, in_place: bool = False) -> int:
    # Hand-built, reason: Terminal rejoins arguments without escaping embedded quotes. URL-safe base64
    # carries the JSON as one word; literal semicolons still use the current terminal.
    terminal = None
    if WINDOWS and not in_place and ";" not in str(repo) + launch.model_dump_json():
        terminal = shutil.which("wt")
    if terminal:
        payload = base64.urlsafe_b64encode(launch.model_dump_json().encode("utf-8")).decode("ascii")
        return subprocess.run([terminal, "new-tab", "-d", str(repo), sys.executable, "-m", "legion.services.channels._overseer", str(repo), payload], check=False).returncode
    home = Path(launch.home)
    agent = _channel.require_agent(_settings_io.load(home), launch.account)
    lock = _home.run_folder(home) / "guardians.lock"
    if not _home.owner_path_safe(lock, home):
        raise OverseerError("guardians.lock is linked; use a real file and folder")
    with ExitStack() as registration:
        with FileLock(lock):
            guardian, assign = _check_admission(repo, home, launch.guardian, choose=launch.choose_guardian, creating=launch.profile is not None)
            profile = _home.create_guardian(home, guardian, launch.profile) if launch.profile is not None else None
            if assign:
                try:
                    for line in _repository.write_guardian(repo, guardian):
                        click.echo(line)
                except (OSError, _repository.RepositoryError):
                    if profile is not None:
                        profile.unlink()
                        profile.parent.rmdir()
                    raise
            registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=repo_key(repo)))
        if launch.saved is not None:
            save_last(repo, home, launch.saved)
        for folder in launch.environment.values():
            Path(folder).mkdir(parents=True, exist_ok=True)
        process = start_bridge(launch, repo)
        try:
            code = run_account(launch.account, launch.arguments, home, cwd=repo, environment=_environment(launch), guardian=guardian, launch_id=launch.launch_id)
        finally:
            if launch.bot_folder is not None:
                stop_bridge(process, Path(launch.bot_folder))
        if agent.tool == "codex":
            _save_codex_thread(repo, home, launch)
        elif code and launch.saved is not None and not _stop_event.stop_raised(home):
            save_last(repo, home, launch.saved.model_copy(update={"session": ""}), only_if_current=True)
        return code


def _validate_project(project: Path) -> None:
    issues = _validate.validate("project", project)
    if issues:
        raise OverseerError("; ".join(issues))


def _prepare_repository(repo: Path, project: Path) -> bool:
    answer = click.prompt(SETUP_QUESTION, default="", show_default=False).strip().lower()
    if answer not in ("", "y", "yes"):
        click.echo("Nothing changed.")
        return False
    for line in _repository.setup(repo, "private", None, None):
        click.echo(line)
    _validate_project(project)
    return True


def run(
    repo: Path,
    home: Path,
    *,
    account: Optional[str] = None,
    guardian: str | None = None,
    tool: Optional[str] = None,
    channels: tuple[str, ...] = (),
    arguments: tuple[str, ...] = (),
    no_channel: bool = False,
    pick: bool = False,
) -> int:
    try:
        repo = _repository.code_root(repo)
    except _repository.RepositoryError:
        raise OverseerError("not a git repository; run legion inside one") from None
    if not _home.settings_path(home).is_file():
        raise OverseerError("No accounts yet. Add one: legion add claude")
    settings = _settings_io.load(home)
    project = repo / PROJECT
    needs_setup = not project.exists()
    if not needs_setup:
        _validate_project(project)
    choose_guardian = guardian is not None
    profile = None
    if guardian is None and interactive() and _repository.read_guardian(repo, home) is None:
        guardian, profile = _ask_guardian(home)
        choose_guardian = True
    guardian, _ = _check_admission(repo, home, guardian, choose=choose_guardian, creating=profile is not None)
    if needs_setup and not interactive():
        raise OverseerError(SETUP_QUESTION)
    owner_launch = not account
    bare = not (account or tool or channels or arguments)
    known = {agent.id for agent in settings.agents}
    last = load_last(repo, home)
    saved_account = last.account if last is not None and last.guardian == guardian and last.account in known else None
    if bare and not pick:
        account = saved_account
        if account is None:
            lease = _lease.state(repo).lease
            if lease is not None and lease.account in known:
                account = lease.account
    selected = _select(settings, account, tool, channels, saved_account)
    if selected.id != saved_account:
        last = None
    saved_session = ""
    if bare and last is not None:
        channels = () if no_channel else tuple(last.channels)
        arguments = tuple(last.arguments)
        no_channel = not channels
        saved_session = last.session
    if not channels and not no_channel:
        channels = _default_channel(settings, selected)
    session, resume = _session(saved_session, selected, home)
    launch = _launch(settings, selected, channels, arguments, session, resume, repo, home, guardian=guardian)
    launch.choose_guardian = choose_guardian
    launch.profile = profile
    launch.saved = LastLaunch(
        account=selected.id,
        guardian=guardian,
        launch_id=launch.launch_id,
        channels=list(channels),
        arguments=list(arguments),
        session="" if selected.tool == "codex" else session,
        previous_sessions=last.previous_sessions if last is not None else {},
    )
    if needs_setup and not _prepare_repository(repo, project):
        return 0
    click.echo(f"{'resuming' if resume else 'starting'} overseer: {selected.id}, channel {', '.join(channels) or 'none'}")
    code = start_launch(repo, launch, in_place=owner_launch)
    if _stop_event.stop_raised(home):
        return code
    if code:
        click.echo(f"the launch failed with exit code {code}", err=True)
    else:
        click.echo(f"launched {selected.id} ({selected.tool}) in {repo}" + "".join(f" channel {channel}" for channel in channels))
    return code


def prepare_resume(repo: Path, home: Path, lease: Lease, session_id: str | None) -> LastLaunch:
    saved = load_last(repo, home)
    if saved is None or saved.account != lease.account or saved.launch_id != lease.launch_id:
        raise ValueError("The saved launch does not match this overseer lease")
    if not saved.guardian:
        raise _missing_guardian(repo)
    settings = _settings_io.load(home)
    agent = _channel.require_agent(settings, saved.account)
    if agent.tool != lease.tool:
        raise ValueError("The saved account tool does not match this overseer lease")
    if session_id is not None and agent.tool != "copilot":
        raise ValueError("--session-id is only used for Copilot self-update")
    tool = get_tool(agent.tool)
    _launchers.target(agent, tool, home)
    if agent.tool == "claude":
        session, resume = _session(saved.session, agent, home)
        if not resume:
            raise ValueError("The current Claude conversation has not been saved yet")
    else:
        session = (lease.session or "") if agent.tool == "codex" else (session_id or "")
    if not CONVERSATION_ID.fullmatch(session):
        raise ValueError("Need the current conversation ID (use /session id and --session-id for Copilot)")
    resume_flags = {"--resume", "--continue", "--session-id"}
    resume_flags.update(("-r", "-c") if agent.tool == "claude" else ("resume",) if agent.tool == "codex" else ())
    if any(word.split("=", 1)[0] in resume_flags for word in saved.arguments):
        raise ValueError("Remove custom resume or session arguments from the overseer launch before self-update")
    # Prepare the arguments and next launch ID. The relaunch checks admission when it starts.
    launch = _launch(settings, agent, tuple(saved.channels), tuple(saved.arguments), session, True, repo, home, guardian=saved.guardian)
    return saved.model_copy(update={"session": session, "launch_id": launch.launch_id})


def relaunch(repo: Path, launch_id: str, line: str, launcher: list[str], observe: Callable[[str, Callable[[], int | None]], None], runtime: Path) -> None:
    if WINDOWS:
        print(line, flush=True)
    marker = runtime / "overseer.runtime"
    command = _run.supervise_runtime(marker, [*launcher, "_resume-overseer"], terminal=not WINDOWS)
    try:
        child = subprocess.Popen(command, cwd=repo)
    except BaseException:
        marker.unlink(missing_ok=True)
        raise
    try:
        observe(launch_id, child.poll)
    except BaseException:
        with suppress(psutil.Error, OSError):
            _process.end_tree(psutil.Process(child.pid))
        with suppress(subprocess.TimeoutExpired):
            child.wait(timeout=1)
            marker.unlink(missing_ok=True)
        raise


def resume_saved(repo: Path, home: Path) -> int:
    saved = load_last(repo, home)
    if (saved is not None and not saved.guardian) or _repository.read_guardian(repo, home) is None:
        raise _missing_guardian(repo)
    if not (repo / PROJECT).is_file():
        raise OverseerError(SETUP_QUESTION)
    if saved is None or not saved.launch_id or not saved.session:
        raise OverseerError("No saved overseer launch to resume after self-update")
    _check_admission(repo, home, saved.guardian)
    result = repo / RESULT
    if not _home.owner_path_safe(result, repo):
        raise OverseerError("The self-update log path contains a link")
    with result.open(encoding="utf-8") as stream:
        line = stream.readline().strip()
    if not line:
        raise OverseerError("The self-update log has no result line")
    settings = _settings_io.load(home)
    agent = _channel.require_agent(settings, saved.account)
    if agent.tool == "codex" and not CONVERSATION_ID.fullmatch(saved.session):
        raise OverseerError("No saved overseer launch to resume after self-update")
    launch = _launch(settings, agent, tuple(saved.channels), tuple(saved.arguments), saved.session, True, repo, home, guardian=saved.guardian)
    launch.launch_id = saved.launch_id
    launch.arguments[-1] = (
        f"{line} Continue as the overseer. Run `legion lease take` to take the lease, read {HANDOFF.as_posix()} and {RESULT.as_posix()}, then report the result on every connected channel."
    )
    return start_launch(repo, launch, in_place=True)


# A regular Windows Terminal tab runs the launch prepared by its parent.
if __name__ == "__main__":
    try:
        raise SystemExit(start_launch(Path(sys.argv[1]), Launch.model_validate_json(base64.urlsafe_b64decode(sys.argv[2])), in_place=True))
    except (OverseerError, _channel.ChannelError, _settings_io.SettingsError, _repository.RepositoryError, OSError, ValueError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        raise SystemExit(1) from None
