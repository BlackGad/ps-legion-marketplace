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
from legion.core._settings_models import Agent, Channel, PersonalisationSettings

WINDOWS = sys.platform == "win32"
SETUP_QUESTION = "This repository is not set up. Set it up (private)? [Y/n]"
PARENT_VARIABLES = ("NO_COLOR", "TERM", "CLAUDECODE", "CLAUDE_CODE_*", "LEGION_ROLE", "LEGION_TASK", "TELEGRAM_STATE_DIR", "TELEGRAM_BOT_TOKEN")
CONVERSATION_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
HANDOFF = Path(".legion/state/handoff.md")
RESULT = Path(".legion/temp/self-update.log")


class OverseerError(Exception):
    pass


class LastLaunch(BaseModel):
    account: str
    guardian: str = ""
    launch_id: str = ""
    channels: list[str] = Field(default_factory=list)
    arguments: list[str] = Field(default_factory=list)
    session: str = ""


# The account starts through legion's own account launch, in this terminal or in a new Terminal tab.
class Launch(BaseModel):
    account: str
    home: str
    arguments: list[str]
    guardian: str
    assign: bool = False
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


def _owned_channel(settings: PersonalisationSettings, channel_id: str, guardian: str) -> Channel:
    for channel in settings.channels:
        if channel.id == channel_id:
            if channel.guardian != guardian:
                raise OverseerError(f"channel '{channel_id}' belongs to Guardian {channel.guardian}")
            return channel
    raise OverseerError(f"unknown channel '{channel_id}'")


def _select(settings: PersonalisationSettings, account: Optional[str], tool: Optional[str], channels: tuple[str, ...], last: Optional[str], guardian: str) -> Agent:
    if account:
        selected = _channel.require_agent(settings, account)
        if tool and selected.tool != tool:
            raise OverseerError(f"account '{account}' is a {selected.tool} account, not {tool}")
        return selected
    eligible = [agent for agent in settings.agents if not tool or agent.tool == tool]
    for channel_id in channels:
        channel = _owned_channel(settings, channel_id, guardian)
        supported = _channel._descriptor(channel.kind).launch
        if tool and tool not in supported:
            raise OverseerError(f"channel '{channel.id}' does not support tool '{tool}'")
        eligible = [agent for agent in eligible if agent.tool in supported and agent.provider is None]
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
        if agent.id == last:
            line += " (last)"
        click.echo(line)
    while True:
        number = click.prompt("Which account leads?", type=int)
        if 1 <= number <= len(eligible):
            return eligible[number - 1]


def _default_channel(settings: PersonalisationSettings, agent: Agent, guardian: str) -> tuple[str, ...]:
    if agent.provider is not None:
        return ()
    return tuple(channel.id for channel in settings.channels if channel.guardian == guardian and agent.tool in _channel._descriptor(channel.kind).launch)


def _replay_channels(settings: PersonalisationSettings, agent: Agent, saved: LastLaunch) -> tuple[str, ...]:
    available = _default_channel(settings, agent, saved.guardian)
    for channel_id in dict.fromkeys(saved.channels):
        if channel_id not in available:
            click.echo(f"channel {channel_id} is no longer available to {saved.guardian}; starting without it", err=True)
    return tuple(channel_id for channel_id in saved.channels if channel_id in available)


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
    channel_args: list[str] = []
    for channel_id in dict.fromkeys(channels):
        binding = _owned_channel(settings, channel_id, guardian)
        descriptor = _channel._descriptor(binding.kind)
        if agent.tool not in descriptor.launch:
            raise OverseerError(f"channel '{binding.id}' does not support tool '{agent.tool}'")
        if agent.provider is not None:
            raise OverseerError(f"account '{agent.id}' runs through Foundry: channels are not available on third-party providers")
        channel_args.extend(descriptor.launch[agent.tool])
        state = (descriptor.state or {}).get(agent.tool)
        if state is None:
            continue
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
    guardians, _ = _home.scan_guardians(home)
    if guardians:
        for number, guardian in enumerate(guardians, 1):
            click.echo(f"{number}) {guardian}")
        create = len(guardians) + 1
        click.echo(f"{create}) Create a new Guardian")
        while True:
            answer = click.prompt(f"Type the number of a Guardian to assign, or {create} to create a new one", default="", show_default=False).strip()
            choice = int(answer) if answer.isdecimal() else 0
            if choice == create:
                break
            if 1 <= choice < create:
                return guardians[choice - 1], None
            click.echo(f"Type a number from 1 to {create}.")
    guardian = click.prompt("Guardian id").strip()
    _home.check_guardian_id(guardian)
    name = click.prompt("Display name", default="", show_default=False).strip()
    if not name:
        raise OverseerError("Display name cannot be blank")
    tone = click.prompt("Persona and tone (one line)", default="", show_default=False).strip()
    if not tone:
        raise OverseerError("Persona and tone cannot be blank")
    return guardian, f"# {name}\n\n## Persona and tone\n{tone}\n"


def _check_admission(repo: Path, home: Path, guardian: str | None, assigned: str | None, *, assign: bool = False, profile: str | None = None) -> str:
    if guardian is None:
        if assigned is None:
            raise _missing_guardian(repo)
        guardian = assigned
    path = _home.guardian_profile(home, guardian)
    key = repo_key(repo)
    awake = dict(_stop_event.awake_guardians(home))
    if guardian in awake:
        raise OverseerError(f"{guardian} is awake in {awake[guardian]}; close that session first")
    for other, repository in awake.items():
        if repository == key:
            raise OverseerError(f"{other} is awake in this repository; close that session first")
    if assigned is not None and assigned != guardian:
        raise OverseerError(f"this repository belongs to {assigned}; delete .legion/guardian to choose again")
    if assigned is None and not assign:
        raise _missing_guardian(repo)
    if profile is not None and path.parent.exists():
        raise OverseerError(f"{guardian} already exists; run legion again")
    if profile is None and not path.is_file():
        raise OverseerError(f"Guardian {guardian} does not exist")
    return guardian


def _save_codex_thread(repo: Path, home: Path, launch: Launch) -> None:
    saved = load_last(repo, home)
    if saved is None or saved.launch_id != launch.launch_id:
        return
    lease = _lease.state(repo).lease
    thread = ""
    if lease is not None and lease.launch_id == launch.launch_id:
        thread = lease.session or ""
    if not CONVERSATION_ID.fullmatch(thread):
        thread = ""
    if saved.session != thread:
        save_last(repo, home, saved.model_copy(update={"session": thread}), only_if_current=True)


def start_launch(repo: Path, launch: Launch, *, in_place: bool = False) -> int:
    if WINDOWS and not in_place:
        # Terminal rejoins arguments without escaping embedded quotes. Carry the JSON as one word.
        serialized = launch.model_dump_json()
        if _run.terminal_accepts([str(repo), sys.executable, serialized]) and (terminal := shutil.which("wt")):
            payload = base64.urlsafe_b64encode(serialized.encode("utf-8")).decode("ascii")
            return subprocess.run([terminal, "new-tab", "-d", str(repo), sys.executable, "-m", "legion.services.channels._overseer", str(repo), payload], check=False).returncode
    home = Path(launch.home)
    agent = _channel.require_agent(_settings_io.load(home), launch.account)
    lock = _home.guardians_lock(home)
    with ExitStack() as registration:
        with FileLock(lock):
            _repository.check_guardian_untracked(repo)
            assigned = _repository.read_guardian(repo, home)
            guardian = _check_admission(repo, home, launch.guardian, assigned, assign=launch.assign, profile=launch.profile)
            if assigned is None:
                for line in _repository.write_guardian(repo, guardian):
                    click.echo(line)
            if launch.profile is not None:
                _home.create_guardian(home, guardian, launch.profile)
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
    project = repo / _repository.PROJECT_FILE
    needs_setup = not project.exists()
    if not needs_setup:
        _validate_project(project)
    assigned = _repository.read_guardian(repo, home)
    assign = guardian is not None
    profile = None
    if guardian is None and assigned is None and interactive():
        guardian, profile = _ask_guardian(home)
        assign = True
    guardian = _check_admission(repo, home, guardian, assigned, assign=assign, profile=profile)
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
    selected = _select(settings, account, tool, channels, saved_account, guardian)
    if selected.id != saved_account:
        last = None
    saved_session = ""
    if bare and last is not None:
        channels = () if no_channel else _replay_channels(settings, selected, last)
        arguments = tuple(last.arguments)
        saved_session = last.session
    elif not no_channel:
        channels = tuple(dict.fromkeys((*channels, *_default_channel(settings, selected, guardian))))
    session, resume = _session(saved_session, selected, home)
    launch = _launch(settings, selected, channels, arguments, session, resume, repo, home, guardian=guardian)
    launch.assign = assign
    launch.profile = profile
    launch.saved = LastLaunch(
        account=selected.id,
        guardian=guardian,
        launch_id=launch.launch_id,
        channels=list(channels),
        arguments=list(arguments),
        session="" if selected.tool == "codex" else session,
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
    # Channel replay happens when the replacement starts, against settings current at that time.
    return saved.model_copy(update={"session": session, "launch_id": uuid.uuid4().hex})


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
    settings = _settings_io.load(home)
    saved = load_last(repo, home)
    if saved is not None and not saved.guardian:
        raise _missing_guardian(repo)
    if not (repo / _repository.PROJECT_FILE).is_file():
        raise OverseerError(SETUP_QUESTION)
    if saved is None or not saved.launch_id or not saved.session:
        raise OverseerError("No saved overseer launch to resume after self-update")
    _check_admission(repo, home, saved.guardian, _repository.read_guardian(repo, home))
    result = repo / RESULT
    if not _home.owner_path_safe(result, repo):
        raise OverseerError("The self-update log path contains a link")
    with result.open(encoding="utf-8") as stream:
        line = stream.readline().strip()
    if not line:
        raise OverseerError("The self-update log has no result line")
    agent = _channel.require_agent(settings, saved.account)
    channels = _replay_channels(settings, agent, saved)
    launch = _launch(settings, agent, channels, tuple(saved.arguments), saved.session, True, repo, home, guardian=saved.guardian)
    if list(channels) != saved.channels:
        launch.saved = saved.model_copy(update={"channels": list(channels)})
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
