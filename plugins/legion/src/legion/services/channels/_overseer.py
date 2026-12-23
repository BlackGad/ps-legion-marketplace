# Account choice and interactive overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

import base64
import os
import re
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

import click
from filelock import FileLock, Timeout
from pydantic import BaseModel, Field

from legion.core import (
    _home,
    _run,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._context import overseer_pack
from legion.core._guardian import Guardian, validate_duty, validate_name
from legion.core._guardian_store import (
    GUARDIAN_RECORD_FIX,
    create_guardian,
    list_guardians,
    read_guardian,
    save_guardian,
)
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    GuardianLaunch,
    launch_path,
    publish_launch,
)
from legion.core._live_launch import LiveLaunch
from legion.core._output import NO_ACCOUNTS, error_line
from legion.core._session_store import (
    create_session,
    list_sessions,
    read_session,
    read_thread,
    save_session,
    save_thread,
)
from legion.core._settings_models import (
    NAME_PATTERN,
    Agent,
    Channel,
    ChannelDescriptor,
    ChannelState,
    PersonalisationSettings,
    resolve_worker,
)
from legion.core._skill_limits import load_skill, tool_label
from legion.services.accounts import _launchers
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launch import run_account
from legion.services.channels import (
    _channel,
    _receivers,
    _telegram,
)
from legion.services.channels._guardian_choice import GuardianChoice, GuardianSelection
from legion.services.repository import _repository

WINDOWS = sys.platform == "win32"
SETUP_QUESTION = "This repository is not set up. Set it up (private)? [Y/n]"
PARENT_VARIABLES = {"NO_COLOR", "LEGION_ROLE", "LEGION_TASK"}
# An agent's tool shell reports TERM=dumb; a real terminal keeps its own TERM so the session gets its colours.
AGENT_TERMINALS = {"", "dumb"}
CHANNEL_CHANGED = "channel settings changed since this launch was prepared; run legion again"


class OverseerError(Exception):
    pass


# The account starts through legion's own account launch, in this terminal or in a new Terminal tab.
class Launch(BaseModel):
    account: str
    home: str
    arguments: list[str]
    guardian: str
    tool: str = ""
    selection: GuardianSelection = "assigned"
    setup_project: bool = False
    had_scaffold: bool = False
    profile: str | None = None
    identity: Guardian | None = None
    session_id: str = ""
    new_thread: str = ""
    environment: dict[str, str] = Field(default_factory=dict)
    channels: dict[str, str] = Field(default_factory=dict)
    required_channels: list[str] = Field(default_factory=list)
    pairing: tuple[str, str] | None = None
    launch_id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=r"^[0-9a-f]{32}$")


def interactive() -> bool:
    return sys.stdin.isatty()


def _owned_channel(settings: PersonalisationSettings, channel_id: str, guardian: str) -> Channel:
    for channel in settings.channels:
        if channel.id == channel_id:
            if channel.guardian != guardian:
                raise OverseerError(f"channel '{channel_id}' belongs to Guardian {channel.guardian}")
            return channel
    raise OverseerError(f"unknown channel '{channel_id}'")


def _can_oversee(tool: str) -> bool:
    return get_tool(tool).can_lead("local")


def _leads(settings: PersonalisationSettings, agent: Agent) -> bool:
    return get_tool(agent.tool).can_lead(resolve_worker(settings, agent.worker).kind)


def _require_overseer(tool: str) -> None:
    if not _can_oversee(tool):
        raise OverseerError(f"Tool {tool} cannot oversee this repository. Choose an overseer account.")


def _select(settings: PersonalisationSettings, account: Optional[str], tool: Optional[str], channels: tuple[str, ...], last: Optional[str], guardian: str) -> Agent:
    if account:
        selected = _channel.require_agent(settings, account)
        if tool and selected.tool != tool:
            raise OverseerError(f"account '{account}' is a {selected.tool} account, not {tool}")
        _require_overseer(selected.tool)
        return selected
    if tool:
        _require_overseer(tool)
    eligible = [agent for agent in settings.agents if _leads(settings, agent) and (not tool or agent.tool == tool)]
    for channel_id in channels:
        channel = _owned_channel(settings, channel_id, guardian)
        supported = _channel._descriptor(channel.kind).tools
        if tool and tool not in supported:
            raise OverseerError(f"channel '{channel.id}' does not support tool '{tool}'")
        eligible = [agent for agent in eligible if agent.tool in supported and agent.provider is None]
    if not settings.agents:
        raise OverseerError(NO_ACCOUNTS)
    if not eligible:
        raise OverseerError("no account fits. Run legion account list to see your accounts or use legion account add <tool> to add a suitable local account.")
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
        click.echo(f"Type a number from 1 to {len(eligible)}.")


def _default_channel(settings: PersonalisationSettings, agent: Agent, guardian: str) -> tuple[str, ...]:
    if agent.provider is not None:
        return ()
    return tuple(channel.id for channel in settings.channels if channel.guardian == guardian and agent.tool in _channel._descriptor(channel.kind).tools)


def _session_plan(agent: Agent, saved: str, home: Path) -> tuple[str, list[str]]:
    plan = getattr(load_skill(agent.tool, "plan.py"), "overseer_session", None)
    folder = _home.home_path(agent.config_dir, home)
    try:
        return plan(saved, folder, get_tool(agent.tool)) if plan else ("", [])
    except OSError:
        if not saved:
            raise
        return "", []


def _launch(
    settings: PersonalisationSettings,
    agent: Agent,
    channels: tuple[str, ...],
    arguments: tuple[str, ...],
    home: Path,
    *,
    repo: Path,
    guardian: str,
    pairing: tuple[str, str] | None = None,
    session_id: str = "",
    resume_args: list[str] | None = None,
) -> Launch:
    tool = get_tool(agent.tool)
    new_thread, session_args = ("", resume_args) if resume_args is not None else _session_plan(agent, "", home)
    full_home = str(_home.full_path(home))
    launch = Launch(
        account=agent.id,
        tool=agent.tool,
        home=full_home,
        arguments=session_args,
        guardian=guardian,
        environment={"LEGION_HOME": full_home},
        pairing=pairing,
        session_id=session_id,
        new_thread=new_thread,
    )
    if channels and agent.provider is not None:
        raise OverseerError(f"account '{agent.id}' runs through Foundry: channels are not available on third-party providers")
    for channel_id in dict.fromkeys(channels):
        binding = _owned_channel(settings, channel_id, guardian)
        descriptor = _channel._descriptor(binding.kind)
        if agent.tool not in descriptor.tools:
            raise OverseerError(f"channel '{binding.id}' does not support tool '{agent.tool}'")
        launch.channels[binding.kind] = binding.id
    name_args = tool.overseer_name_args
    if name_args is not None and (not session_id or name_args.on_resume):
        name = f"{guardian} · {repo.name}" if guardian else repo.name
        launch.arguments.extend(argument.replace("{name}", name) for argument in name_args.arguments)
    launch.arguments.extend(arguments)
    return launch


def _launch_arguments(launch: Launch, tool: str) -> list[str]:
    kinds = [launch.pairing[0]] if launch.pairing is not None else launch.channels
    integrations = [_channel._descriptor(kind).tools[tool] for kind in kinds]
    attach = [arg for ref in integrations for arg in ref.attach]
    separator = next((ref.prompt_separator for ref in integrations if ref.prompt_separator), None)
    prompt = "finish channel pairing" if launch.pairing is not None else "start overseer"
    return [*launch.arguments, *attach, *get_tool(tool).overseer_args, *([separator] if separator else []), prompt]


def _token_path(folder: Path, state: ChannelState, home: Path) -> Path:
    token = folder / state.token_file
    if not _home.owner_path_safe(token, home):
        raise OverseerError(_home.link_refusal(token))
    return token


def _require_token(folder: Path, state: ChannelState, home: Path) -> None:
    token = _token_path(folder, state, home)
    if not token.is_file():
        raise OverseerError(f"{token} is missing; {state.setup}")


def _check_requested_channels(home: Path, settings: PersonalisationSettings, guardian: str, channels: tuple[str, ...]) -> None:
    if channels:
        busy = {channel: row for row in _stop_event.awake_launches(home) for channel in row.channels}
        for channel in channels:
            if holder := busy.get(channel):
                _owned_channel(settings, channel, guardian)
                raise OverseerError(f"channel {channel} is used by {holder.session_label}; close it first")


def _admit_channels(settings: PersonalisationSettings, agent: Agent, launch: Launch, home: Path, busy: dict[str, LiveLaunch]) -> dict[str, Path]:
    if launch.channels and (agent.tool != launch.tool or agent.provider is not None):
        raise OverseerError(CHANNEL_CHANGED)
    folders: dict[str, Path] = {}
    for kind, channel_id in list(launch.channels.items()):
        if not any(row.id == channel_id and row.kind == kind and row.guardian == launch.guardian for row in settings.channels):
            raise OverseerError(CHANNEL_CHANGED)
        descriptor = _channel._descriptor(kind)
        if agent.tool not in descriptor.tools:
            raise OverseerError(CHANNEL_CHANGED)
        state = descriptor.states.get(agent.tool)
        folder = _home.channel_folder(state.folder, channel_id, home) if state is not None else None
        holder = busy.get(channel_id)
        if holder is not None:
            reason = f"channel {channel_id} is used by {holder.session_label}"
            if channel_id in launch.required_channels:
                raise OverseerError(f"{reason}; close it first")
            del launch.channels[kind]
            click.echo(f"{reason}; starting without it", err=True)
            continue
        if state is not None and folder is not None:
            if reason := _receivers.check_receiver(folder, descriptor, home):
                if channel_id in launch.required_channels:
                    raise OverseerError(reason)
                del launch.channels[kind]
                click.echo(f"channel {channel_id} is busy; starting without it. {reason}", err=True)
                continue
            _require_token(folder, state, home)
            folders[kind] = folder
    return folders


def _environment(launch: Launch) -> dict[str, str]:
    environment = {name: value for name, value in _run.launch_environment().items() if name.upper() not in PARENT_VARIABLES and not (name.upper() == "TERM" and value in AGENT_TERMINALS)}
    return environment | launch.environment


def _missing_guardian(repo: Path) -> OverseerError:
    return OverseerError(f"no Guardian is assigned to {repo}; run legion in a terminal or pass --guardian <id>")


def _choose_guardian(home: Path) -> str | None:
    listing = list_guardians(home)
    guardians = listing.guardians
    for identifier, problem in listing.problems.items():
        if identifier not in guardians:
            click.echo(_validate.problem_line(problem))
    if guardians:
        for number, (identifier, guardian) in enumerate(guardians.items(), 1):
            label = f"{guardian.name} ({identifier})" if guardian and guardian.name != identifier else identifier
            if issue := listing.problems.get(identifier):
                label = f"{label} — {issue['problem']}"
            click.echo(f"{number}) {label}")
        create = len(guardians) + 1
        click.echo(f"{create}) Create a new Guardian")
        choice = click.prompt(f"Type the number of a Guardian to assign, or {create} to create a new one", type=click.IntRange(1, create))
        if choice < create:
            return list(guardians)[choice - 1]
    return None


def _ask_name(default: str) -> str:
    while True:
        name = click.prompt("Guardian name", default=default).strip()
        try:
            validate_name(name)
        except ValueError as error:
            click.echo(str(error))
        else:
            return name


def _ask_duty() -> str:
    while True:
        duty = click.prompt("Guardian duty", default="developer").strip()
        try:
            validate_duty(duty)
        except ValueError as error:
            click.echo(str(error))
        else:
            return duty


def _new_guardian(home: Path) -> Guardian:
    name = _ask_name("Guardian")
    words = [re.sub(r"[^a-z0-9-]", "", word) for word in name.lower().split()]
    base = re.sub(r"^[^a-z]+", "", "-".join(filter(None, words))) or "guardian"
    folder = _home.guardians_folder(home)
    guardian = base
    suffix = 2
    while os.path.lexists(folder / guardian):
        guardian = f"{base}-{suffix}"
        suffix += 1
    click.echo(f"Guardian id: {guardian}")
    return Guardian(guardian, name, [_ask_duty()])


def _ask_profile(name: str) -> str:
    tone = click.prompt("Persona and tone (optional, you can change it later in conversation)", default="", show_default=False).strip()
    profile = f"# {name}\n"
    if tone:
        profile += f"\n## Persona and tone\n{tone}\n"
    return profile


def _check_guardian(home: Path, guardian: str, profile: str | None) -> None:
    path = _home.guardian_profile(home, guardian)
    if profile is not None and path.parent.exists():
        raise OverseerError(f"{guardian} already exists; run legion again")
    if profile is None and not path.is_file():
        raise OverseerError(f"Guardian {guardian} does not exist")


def _needs_identity(guardian: str) -> OverseerError:
    return OverseerError(f"Guardian {guardian} needs a name and duty. Run legion --guardian {guardian} in a terminal.")


def _read_identity(home: Path, guardian: str) -> Guardian | None:
    try:
        return read_guardian(home, guardian)
    except ValueError as error:
        raise OverseerError(_validate.problem_line(_validate.finding(str(error), GUARDIAN_RECORD_FIX))) from None


def _select_guardian(repo: Path, home: Path, explicit: str | None) -> GuardianChoice:
    guardian = explicit
    selection: GuardianSelection = "explicit"
    if guardian is None:
        guardian = _repository.read_guardian(repo, home)
        selection = "assigned"
        if guardian is None:
            if not interactive():
                raise _missing_guardian(repo)
            selection = "first"
            guardian = _choose_guardian(home)
            if guardian is None:
                identity = _new_guardian(home)
                profile = _ask_profile(identity.name)
                _check_guardian(home, identity.id, profile)
                return GuardianChoice(identity.id, selection, identity, profile)
    _check_guardian(home, guardian, None)
    if _read_identity(home, guardian) is not None:
        return GuardianChoice(guardian, selection)
    if not interactive():
        raise _needs_identity(guardian)
    identity = Guardian(guardian, _ask_name(_guardian_name(home, guardian)), [_ask_duty()])
    return GuardianChoice(guardian, selection, identity)


@contextmanager
def _claim_repository(repo: Path, home: Path, launch: Launch) -> Iterator[str]:
    if launch.had_scaffold and not (repo / ".legion").exists():
        raise OverseerError("this repository was dismissed during launch; run legion again")
    _repository.check_guardian_untracked(repo)
    assigned = _repository.read_guardian(repo, home)
    guardian = launch.guardian
    if assigned is None and launch.selection == "assigned":
        raise _missing_guardian(repo)
    if assigned is not None and assigned != guardian and launch.selection != "explicit":
        raise OverseerError("the assigned Guardian changed during launch; run legion again")
    _check_guardian(home, guardian, launch.profile)
    identity = launch.identity
    existing = _read_identity(home, guardian)
    if existing is None and identity is None:
        raise _needs_identity(guardian)
    # The caller checks the channel and prepares the project when needed before committing the claim.
    yield guardian
    if identity is not None and existing is None:
        if launch.profile is None:
            save_guardian(home, identity)
        else:
            create_guardian(home, identity, launch.profile)
    if assigned is None:
        for line in _repository.write_guardian(repo, guardian):
            click.echo(line)


def _pairing_descriptor(kind: str) -> tuple[ChannelDescriptor, ChannelState]:
    descriptor = _channel._descriptor(kind)
    state = descriptor.states.get(descriptor.pairing_tool or "")
    if state is None:
        raise OverseerError(f"{kind} does not support pairing")
    return descriptor, state


def _check_pairing_rows(settings: PersonalisationSettings, kind: str, channel: str, guardian: str | None) -> None:
    if any(row.id == channel for row in settings.channels):
        raise OverseerError(f"channel {channel} already exists")
    for row in settings.channels:
        if guardian is not None and row.kind == kind and row.guardian == guardian:
            raise OverseerError(f"{guardian} already owns {kind} channel {row.id}")


def _check_pairing_agent(agent: Agent, required: str) -> None:
    if agent.tool != required:
        raise OverseerError(f"pairing requires a {tool_label(required)} account")
    if agent.provider is not None:
        raise OverseerError(f"pairing requires a {tool_label(required)} subscription account")
    _require_overseer(agent.tool)


def _pairing_paths(home: Path, state: ChannelState, channel: str) -> tuple[Path, Path]:
    folder = _home.channel_folder(state.folder, channel, home)
    token = _token_path(folder, state, home)
    lock = folder / "pairing.lock"
    if not _home.owner_path_safe(lock, home):
        raise OverseerError(_home.link_refusal(lock))
    for parent in (folder.parent, folder):
        if parent.exists() and not parent.is_dir():
            raise OverseerError(f"{parent} must be a directory")
    if token.exists() and not token.is_file():
        raise OverseerError(f"{token} must be a file")
    return token, lock


def _admit_pairing(settings: PersonalisationSettings, agent: Agent, home: Path, guardian: str, kind: str, channel: str, registration: ExitStack) -> tuple[Path, bool]:
    _check_pairing_rows(settings, kind, channel, guardian)
    descriptor, state = _pairing_descriptor(kind)
    _check_pairing_agent(agent, descriptor.pairing_tool or "")
    token, lock = _pairing_paths(home, state, channel)
    if not token.is_file():
        return token, False
    if reason := _receivers.check_receiver(token.parent, descriptor, home):
        raise _channel.ChannelError(reason)
    try:
        registration.enter_context(FileLock(lock, timeout=0))
    except Timeout:
        raise OverseerError(f"channel {channel} is being paired in another session") from None
    return token, True


def _create_pairing_folder(kind: str, token: Path, pairing_command: str) -> None:
    folder = token.parent
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        folder.mkdir()
    except FileExistsError:
        if not folder.is_dir():
            raise
    pairing = _channel._descriptor(kind).pairing
    if pairing is None:
        click.echo(f"Save the credential privately in {token}, then run {pairing_command}.")
        return
    for step in pairing.steps:
        click.echo(step.format(token_path=token, command=pairing_command))


def _launch_command(repo: Path, serialized: str) -> list[str]:
    payload = base64.urlsafe_b64encode(serialized.encode("utf-8")).decode("ascii")
    return [sys.executable, "-m", "legion.services.channels._overseer", str(repo), payload]


def _refresh_telegram_menu(channel: str | None, home: Path) -> None:
    if channel is None:
        return
    click.echo("checking: telegram menu", err=True)
    try:
        click.echo(_telegram.menu(channel, home))
    except (_telegram.TelegramError, _channel.ChannelError, OSError, RuntimeError) as error:
        reason = " ".join(str(error).split())
        click.echo(f"warning: Telegram menu for channel {channel}: {reason}", err=True)


def _announce_context_size(home: Path, context: GuardianLaunch) -> None:
    try:
        warning = overseer_pack(home, context).size_warning
    except Exception:
        return  # The size preview must not prevent a session from starting.
    if warning:
        click.echo(warning, err=True)


def _admit_session(repo: Path, home: Path, launch: Launch, guardian: str, agent: Agent) -> None:
    if launch.pairing is not None:
        return
    if not launch.session_id:
        launch.session_id = create_session(home, guardian, agent.tool, agent.id, repo).id
        if launch.new_thread:
            save_thread(home, launch.session_id, launch.new_thread)
        return
    session = read_session(home, launch.session_id)
    same_folder = _home.same_path(_home.resolve_directory(session.folder), _home.resolve_directory(repo))
    if session.guardian != guardian or session.tool != agent.tool or session.account != agent.id or not same_folder:
        raise OverseerError(f"session {session.id} changed during launch; run legion again")
    save_session(home, replace(session, last_used=max(session.last_used, datetime.now(UTC))))


def _announce_session(launch: Launch, live: list[LiveLaunch], repository: str, connection: str, *, resumed: bool) -> None:
    if launch.pairing is None:
        click.echo(f"{'resuming' if resumed else 'starting'} overseer: {launch.account}, {connection}", err=True)
    if launch.session_id:
        if any(row.session_id and row.guardian == launch.guardian and row.repository == repository for row in live):
            click.echo("this Guardian's sessions in this repository share the handoff file", err=True)
        click.echo(f"session {launch.session_id}", err=True)


def start_launch(repo: Path, launch: Launch, *, in_place: bool = False, pairing_command: str = "this again") -> int:
    launch.had_scaffold = launch.had_scaffold or (repo / ".legion").exists()
    if WINDOWS and not in_place:
        # Terminal rejoins arguments without escaping embedded quotes. Carry the JSON as one word.
        serialized = launch.model_dump_json()
        if _run.terminal_accepts([str(repo), sys.executable, serialized]) and (terminal := shutil.which("wt")):
            code = subprocess.run([terminal, "new-tab", "-d", str(repo), *_launch_command(repo, serialized)], check=False).returncode
            if code:
                click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
            else:
                click.echo(f"opened {launch.account} in a new tab")
            return code
    home = Path(launch.home)
    lock = _home.guardians_lock(home)
    resumed = bool(launch.session_id)
    repository = _home.repo_key(repo)
    with ExitStack() as registration:
        with FileLock(lock):
            live = list(_stop_event.awake_launches(home))
            if resumed and any(row.session_id == launch.session_id for row in live):
                raise OverseerError(f"session {launch.session_id} is already running; run legion again to start a new session")
            busy = {channel: row for row in live for channel in row.channels}
            needs_token = None
            with _claim_repository(repo, home, launch) as guardian:
                settings = _settings_io.load(home)
                try:
                    agent = _channel.require_agent(settings, launch.account)
                except _channel.ChannelError:
                    if launch.channels:
                        raise OverseerError(CHANNEL_CHANGED) from None
                    raise
                _require_overseer(agent.tool)
                folders = _admit_channels(settings, agent, launch, home, busy)
                if launch.pairing is not None:
                    kind, channel = launch.pairing
                    token, ready = _admit_pairing(settings, agent, home, guardian, kind, channel, registration)
                    if ready:
                        folders[kind] = token.parent
                    else:
                        needs_token = kind, token
                if launch.setup_project:
                    _prepare_repository(repo)
            if needs_token is not None:
                kind, token = needs_token
                _create_pairing_folder(kind, token, pairing_command)
                return 0
            _admit_session(repo, home, launch, guardian, agent)
            claimed = frozenset([launch.pairing[1]] if launch.pairing is not None else launch.channels.values())
            registration.enter_context(
                _stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=repository, session_id=launch.session_id, channels=claimed)
            )
            channel_kind, channel = next(iter(launch.channels.items()), ("", ""))
        connection = ", ".join(f"channel {name}" for name in launch.channels.values()) or "console only"
        _announce_session(launch, live, repository, connection, resumed=resumed)
        context = GuardianLaunch(agent.tool, agent.id, launch.launch_id, guardian, _home.resolve_directory(repo), channel, channel_kind, launch.pairing, launch.session_id)
        _announce_context_size(home, context)
        with ExitStack() as receivers:

            def prepare_session(environment: dict[str, str]) -> None:
                if not (launch_id := environment.get(LAUNCH_ID)):
                    return
                receipt = launch_path(home, launch_id)
                publish_launch(receipt, agent.tool, agent.id, guardian=guardian, repo=repo, channel=channel, channel_kind=channel_kind, pairing=launch.pairing, session_id=launch.session_id)
                registration.callback(receipt.unlink, missing_ok=True)
                if launch.pairing is not None:
                    kind, pairing_channel = launch.pairing
                    environment[PAIRING_KIND] = kind
                    environment[PAIRING] = pairing_channel
                    click.echo(f"starting pairing for channel {pairing_channel} on {launch.account}", err=True)
                else:
                    _refresh_telegram_menu(launch.channels.get("telegram"), home)
                _receivers.start_receivers(launch, repo, home, settings, folders, environment, receivers)

            code = run_account(
                agent,
                _launch_arguments(launch, agent.tool),
                home,
                cwd=repo,
                environment=_environment(launch),
                guardian=guardian,
                launch_id=launch.launch_id,
                channels=folders,
                before_start=prepare_session,
            )
    if launch.pairing is None:
        _report_launch_result(code, home, repo, agent, connection, resumed=resumed)
    return code


def _validate_project(project: Path) -> None:
    issues = _validate.project_issues(project)
    if issues:
        raise OverseerError("; ".join(issues))


def _confirm_repository_setup(*, retry: bool) -> bool:
    while True:
        answer = click.prompt(SETUP_QUESTION, default="", show_default=False).strip().lower()
        if answer in ("", "y", "yes"):
            return True
        if answer in ("n", "no") or not retry:
            click.echo("Nothing changed.")
            return False
        click.echo("Answer yes or no.")


def _prepare_repository(repo: Path) -> None:
    project = repo / _repository.PROJECT_FILE
    if not project.exists():
        for line in _repository.setup(repo, "private", None, None):
            click.echo(line)
    _validate_project(project)


def _pairing_state(settings: PersonalisationSettings, pair: str, kind: str, home: Path, guardian: str | None = None) -> None:
    if not re.fullmatch(NAME_PATTERN, pair):
        raise OverseerError(f"id '{pair}' must match ^{NAME_PATTERN}$")
    _, state = _pairing_descriptor(kind)
    if not interactive():
        raise OverseerError("pairing requires an interactive terminal")
    _check_pairing_rows(settings, kind, pair, guardian)
    _pairing_paths(home, state, pair)


def _pairing_agents(settings: PersonalisationSettings, required: str | None) -> list[Agent]:
    return [agent for agent in settings.agents if agent.tool == required and agent.provider is None and _leads(settings, agent)]


def _check_pairing_account(settings: PersonalisationSettings, kind: str, account: str | None, tool: str | None) -> None:
    required = _channel._descriptor(kind).pairing_tool or ""
    if tool is not None and tool != required:
        raise OverseerError(f"pairing requires a {tool_label(required)} account")
    _require_overseer(required)
    if account is not None:
        _check_pairing_agent(_channel.require_agent(settings, account), required)
    elif not _pairing_agents(settings, required):
        raise OverseerError(f"pairing requires a {tool_label(required)} subscription account")


def _guardian_name(home: Path, guardian: str) -> str:
    try:
        if identity := read_guardian(home, guardian):
            return identity.name
        profile = _home.guardian_profile(home, guardian)
        if profile.is_file():
            for line in profile.read_text(encoding="utf-8").splitlines():
                if line.startswith("# ") and (name := line[2:].strip()):
                    return name
    except (OSError, ValueError):
        pass
    return guardian


def _pairing_channels(settings: PersonalisationSettings, kind: str, state: ChannelState, home: Path) -> dict[str, str | None]:
    channels: dict[str, str | None] = {row.id: _guardian_name(home, row.guardian) for row in settings.channels if row.kind == kind}
    bound = {row.id for row in settings.channels}
    folder = _home.channel_folder(state.folder, "", home)
    if _home.owner_path_safe(folder, home) and folder.is_dir():
        for entry in folder.iterdir():
            if entry.name not in bound and re.fullmatch(NAME_PATTERN, entry.name) and not _home.is_reparse(entry) and entry.is_dir():
                channels[entry.name] = None
    return channels


def _ask_pairing(settings: PersonalisationSettings, home: Path, guardian: str, kinds: list[tuple[str, str]]) -> tuple[str, str] | None:
    click.echo("1) Console only")
    for number, (_, label) in enumerate(kinds, 2):
        click.echo(f"{number}) {label}")
    choice = click.prompt("How do you want to connect?", type=click.IntRange(1, len(kinds) + 1))
    if choice == 1:
        return None
    kind, _ = kinds[choice - 2]
    _, state = _pairing_descriptor(kind)
    channels = _pairing_channels(settings, kind, state, home)
    existing = sorted(channels)
    for number, channel in enumerate(existing, 1):
        owner = channels[channel]
        entry = f"{channel} (occupied by {owner})" if owner is not None else channel
        click.echo(f"{number}) {entry}")
    create = len(existing) + 1
    click.echo(f"{create}) Create a new channel")
    while True:
        choice = click.prompt("Which channel?", type=click.IntRange(1, create))
        if choice == create:
            break
        pair = existing[choice - 1]
        if (owner := channels[pair]) is not None:
            click.echo(f"{pair} is occupied by {owner}.")
            continue
        try:
            _pairing_state(settings, pair, kind, home, guardian)
        except (OverseerError, ValueError) as error:
            click.echo(str(error))
            continue
        return kind, pair
    while True:
        pair = click.prompt("Channel id", default=f"{guardian}-{kind}").strip()
        try:
            _pairing_state(settings, pair, kind, home, guardian)
            if _home.channel_folder(state.folder, pair, home).exists():
                raise OverseerError(f"channel {pair} already exists; enter an unused channel id")
        except (OverseerError, ValueError) as error:
            click.echo(str(error))
            continue
        return kind, pair


def _start_pairing(repo: Path, home: Path, launch: Launch, *, needs_setup: bool, pairing_command: str) -> int:
    if needs_setup and not _confirm_repository_setup(retry=launch.profile is not None):
        return 0
    launch.setup_project = needs_setup
    code = start_launch(repo, launch, in_place=True, pairing_command=pairing_command)
    if code and not _stop_event.stop_raised(home):
        click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
    return code


def _report_launch_result(code: int, home: Path, repo: Path, agent: Agent, connection: str, *, resumed: bool) -> None:
    if _stop_event.stop_raised(home):
        return
    if code:
        click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
        if resumed:
            click.echo(f"to start a new session, run legion --account {agent.id}", err=True)
    else:
        click.echo(f"launched {agent.id} ({agent.tool}) in {repo}, {connection}")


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
    pair: str | None = None,
    kind: str | None = None,
) -> int:
    if pair is not None and (channels or no_channel):
        raise OverseerError("--pair cannot be combined with --channel or --no-channel")
    if pair is None and kind is not None:
        raise OverseerError("--kind requires --pair")
    if channels and no_channel:
        raise OverseerError("choose --channel or --no-channel, not both")
    try:
        repo = _repository.code_root(repo)
    except _repository.RepositoryError:
        raise OverseerError("not a git repository; run legion inside one") from None
    if not _home.settings_path(home).is_file():
        raise OverseerError(NO_ACCOUNTS)
    settings = _settings_io.load(home)
    pairing_kind = "telegram" if kind is None else kind
    if pair is not None:
        _pairing_state(settings, pair, pairing_kind, home)
        _check_pairing_account(settings, pairing_kind, account, tool)
    project = repo / _repository.PROJECT_FILE
    scaffold = repo / ".legion"
    had_scaffold = scaffold.exists()
    needs_setup = any(not (scaffold / name).is_file() for name in _home.REQUIRED_FILES)
    if project.exists():
        _validate_project(project)
    choice = _select_guardian(repo, home, guardian)
    guardian, selection = choice.id, choice.selection
    pairing_command = "this again"
    if selection == "first" and pair is None and not (pick or channels or no_channel):
        owned = {row.kind for row in settings.channels if row.guardian == guardian}
        kinds = [
            (descriptor.id, descriptor.pairing.label)
            for descriptor in _channel.descriptors()
            if descriptor.pairing is not None
            and descriptor.id not in owned
            and tool in (None, descriptor.pairing_tool)
            and any(account is None or agent.id == account for agent in _pairing_agents(settings, descriptor.pairing_tool))
        ]
        if kinds:
            pairing = _ask_pairing(settings, home, guardian, kinds)
            no_channel = pairing is None and not owned
            if pairing is not None:
                pairing_kind, pair = pairing
                pairing_command = f"legion --pair {pair} --kind {pairing_kind}"
    if pair is not None:
        _check_pairing_rows(settings, pairing_kind, pair, guardian)
        required = _channel._descriptor(pairing_kind).pairing_tool
        eligible = settings.model_copy(update={"agents": _pairing_agents(settings, required)})
        selected = _select(eligible, account, required, (), None, guardian)
        launch = _launch(settings, selected, (), arguments, home, repo=repo, guardian=guardian, pairing=(pairing_kind, pair))
        launch.selection, launch.profile, launch.identity = selection, choice.profile, choice.identity
        launch.had_scaffold = had_scaffold
        return _start_pairing(repo, home, launch, needs_setup=needs_setup, pairing_command=pairing_command)
    if needs_setup and not interactive():
        raise OverseerError(SETUP_QUESTION)
    launch = _select_launch(repo, home, settings, guardian, account, tool, channels, arguments, no_channel=no_channel, pick=pick)
    launch.selection, launch.profile, launch.identity = selection, choice.profile, choice.identity
    launch.had_scaffold = had_scaffold
    if needs_setup and not _confirm_repository_setup(retry=choice.profile is not None):
        return 0
    launch.setup_project = needs_setup
    return start_launch(repo, launch, in_place=not account)


def _select_launch(
    repo: Path,
    home: Path,
    settings: PersonalisationSettings,
    guardian: str,
    account: str | None,
    tool: str | None,
    channels: tuple[str, ...],
    arguments: tuple[str, ...],
    *,
    no_channel: bool,
    pick: bool,
) -> Launch:
    use_saved_account = not (account or tool or channels)
    continues = use_saved_account and not no_channel
    _check_requested_channels(home, settings, guardian, channels)
    known = {agent.id: agent for agent in settings.agents if _leads(settings, agent)}
    sessions = []
    if use_saved_account or pick:
        sessions = [
            session for session in list_sessions(home, lambda message: click.echo(message, err=True)) if session.guardian == guardian and _home.same_path(_home.resolve_directory(session.folder), repo)
        ]
    last = sessions[0] if sessions else None
    previous = known.get(last.account) if last else None
    if last and previous and previous.tool != last.tool:
        previous = None
    saved_account = previous.id if previous else None
    selected = _select(settings, account, tool, channels, saved_account, guardian) if pick or not use_saved_account else previous
    resume_args = None
    session_id = ""
    if continues and (not pick or (selected and selected.id == saved_account)):
        running = {row.session_id for row in _stop_event.awake_launches(home)}
        for session in sessions:
            if pick and session.account != saved_account:
                continue
            agent = known.get(session.account)
            if session.id in running:
                click.echo(f"session {session.id} is already running; starting a new session", err=True)
                break
            if agent is None or agent.tool != session.tool:
                click.echo(f"session {session.id} has no available account; restore {session.account} or choose another account", err=True)
                continue
            try:
                thread = read_thread(home, session.id)
            except ValueError as error:
                click.echo(f"{error}; looking for an older session", err=True)
                continue
            if thread:
                planned, words = _session_plan(agent, thread, home)
                if planned == thread and words:
                    selected, session_id, resume_args = agent, session.id, words
                    break
            elif not _session_plan(agent, "", home)[0]:
                # A start without a chosen ID can leave a conversation the launcher never saw.
                message = f"session {session.id} has no recorded conversation; starting a new session."
                hint = get_tool(agent.tool).hooks.hint
                click.echo(f"{message} {hint}" if hint else message, err=True)
                selected = agent
                break
            click.echo(f"session {session.id} has no available conversation; looking for an older session", err=True)
    if selected is None:
        selected = _select(settings, account, tool, channels, saved_account, guardian)
    required_channels = list(channels)
    if not no_channel:
        channels = tuple(dict.fromkeys((*channels, *_default_channel(settings, selected, guardian))))
    launch = _launch(settings, selected, channels, arguments, home, repo=repo, guardian=guardian, session_id=session_id, resume_args=resume_args)
    launch.required_channels = required_channels
    return launch


# A regular Windows Terminal tab runs the launch prepared by its parent.
if __name__ == "__main__":
    try:
        prepared = Launch.model_validate_json(base64.urlsafe_b64decode(sys.argv[2]))
        raise SystemExit(start_launch(Path(sys.argv[1]), prepared, in_place=True))
    except (OverseerError, _channel.ChannelError, _launchers.LauncherError, _settings_io.SettingsError, _repository.RepositoryError, OSError, ValueError) as error:
        line = " ".join(str(error).split())
        click.echo(line, err=True)
        raise SystemExit(1) from None
