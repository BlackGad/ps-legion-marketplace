# Account eligibility and overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

import os
import re
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Optional

import click
from filelock import FileLock, Timeout

from legion.core import (
    _home,
    _run,
    _settings_io,
    _stop_event,
    _validate,
)
from legion.core._context import overseer_pack
from legion.core._guardian import Guardian
from legion.core._guardian_store import (
    GUARDIAN_RECORD_FIX,
    create_guardian,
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
from legion.core._reads import Reads
from legion.core._session_store import (
    SHORT_ID,
    create_session,
    list_sessions,
    read_session,
    read_thread,
    remove_unstarted_session,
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
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launch import run_account
from legion.services.channels import (
    _channel,
    _receivers,
    _telegram,
)
from legion.services.channels._guardian_choice import GuardianChoice, GuardianSelection
from legion.services.repository import _repository

SETUP_QUESTION = "This repository is not set up. Set it up (private)? [Y/n]"
LAUNCH_OPTIONS = "legion --guardian <id> --account <id>"
PARENT_VARIABLES = {"NO_COLOR", "LEGION_ROLE", "LEGION_TASK"}
# An agent's tool shell reports TERM=dumb; a real terminal keeps its own TERM so the session gets its colours.
AGENT_TERMINALS = {"", "dumb"}
CHANNEL_CHANGED = "channel settings changed since this launch was prepared; run legion again"


class OverseerError(Exception):
    def __init__(self, message: str, *, accounts: Sequence[Agent] | None = None, last: str | None = None) -> None:
        super().__init__(message)
        self.accounts = accounts
        self.last = last


@dataclass
class Launch:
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
    thread: str = ""
    new_conversation: bool = False
    environment: dict[str, str] = field(default_factory=dict)
    channels: dict[str, str] = field(default_factory=dict)
    required_channels: list[str] = field(default_factory=list)
    pairing: tuple[str, str] | None = None
    launch_id: str = field(default_factory=lambda: uuid.uuid4().hex)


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


def _select(settings: PersonalisationSettings, account: Optional[str], tool: Optional[str], channels: tuple[str, ...], guardian: str) -> Agent:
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
        raise OverseerError(NO_ACCOUNTS, accounts=[])
    if not eligible:
        raise OverseerError("no account fits. Run legion account list to see your accounts or use legion account add <tool> to add a suitable local account.", accounts=[])
    if len(eligible) == 1:
        return eligible[0]
    raise OverseerError(f"Choose an account with {LAUNCH_OPTIONS}", accounts=eligible)


def _default_channel(settings: PersonalisationSettings, agent: Agent, guardian: str) -> tuple[str, ...]:
    if agent.provider is not None:
        return ()
    return tuple(channel.id for channel in settings.channels if channel.guardian == guardian and agent.tool in _channel._descriptor(channel.kind).tools)


def _session_plan(agent: Agent, saved: str, home: Path) -> tuple[str, list[str]]:
    plan = getattr(load_skill(agent.tool, "plan.py"), "overseer_session", None)
    if plan is None:
        return "", []
    folder = _home.home_path(agent.config_dir, home)
    tool = get_tool(agent.tool)
    try:
        return plan(saved, folder, tool)
    except OSError:
        if not saved:
            raise
        return plan("", folder, tool)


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
        thread=new_thread,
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


def _check_requested_channels(home: Path, settings: PersonalisationSettings, guardian: str, channels: tuple[str, ...]) -> None:
    if channels:
        busy = {channel: row for row in _stop_event.awake_launches(home) for channel in row.channels}
        for channel in channels:
            if holder := busy.get(channel):
                _owned_channel(settings, channel, guardian)
                raise OverseerError(f"channel {channel} is used by {holder.session_label}; close it first")


def _admit_channels(settings: PersonalisationSettings, agent: Agent, launch: Launch, home: Path, busy: dict[str, LiveLaunch], warnings: list[str]) -> dict[str, Path]:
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
            if holder.session_id != launch.session_id:
                warnings.append(f"{reason}; starting without it")
            continue
        if state is not None and folder is not None:
            if reason := _receivers.check_receiver(folder, descriptor, home):
                if channel_id in launch.required_channels:
                    raise OverseerError(reason)
                del launch.channels[kind]
                warnings.append(f"channel {channel_id} is busy; starting without it. {reason}")
                continue
            token = _token_path(folder, state, home)
            if not token.is_file():
                reason = f"{token} is missing; {state.setup}"
                if channel_id in launch.required_channels:
                    raise OverseerError(reason)
                del launch.channels[kind]
                warnings.append(f"Starting without channel {channel_id}. {reason}")
                continue
            folders[kind] = folder
    return folders


def _environment(launch: Launch) -> dict[str, str]:
    environment = {name: value for name, value in _run.launch_environment().items() if name.upper() not in PARENT_VARIABLES and not (name.upper() == "TERM" and value in AGENT_TERMINALS)}
    return environment | launch.environment


def new_guardian_id(home: Path, name: str) -> str:
    words = [re.sub(r"[^a-z0-9-]", "", word) for word in name.lower().split()]
    base = re.sub(r"^[^a-z]+", "", "-".join(filter(None, words))) or "guardian"
    folder = _home.guardians_folder(home)
    guardian = base
    suffix = 2
    while os.path.lexists(folder / guardian):
        guardian = f"{base}-{suffix}"
        suffix += 1
    return guardian


def _check_guardian(home: Path, guardian: str, profile: str | None) -> None:
    path = _home.guardian_profile(home, guardian)
    if profile is not None and path.parent.exists():
        raise OverseerError(f"{guardian} already exists; run legion again")
    if profile is None and not path.is_file():
        raise OverseerError(f"Guardian {guardian} does not exist")


def _read_identity(home: Path, guardian: str) -> Guardian | None:
    try:
        return read_guardian(home, guardian)
    except ValueError as error:
        raise OverseerError(_validate.problem_line(_validate.finding(str(error), GUARDIAN_RECORD_FIX))) from None


def read_identity(home: Path, guardian: str) -> Guardian | None:
    _check_guardian(home, guardian, None)
    return _read_identity(home, guardian)


def assigned_guardian(repo: Path, home: Path, explicit: str | None) -> GuardianChoice | None:
    if explicit is not None:
        return GuardianChoice(explicit, "explicit")
    guardian = _repository.read_guardian(repo, home)
    return GuardianChoice(guardian, "assigned") if guardian is not None else None


def require_identity(home: Path, guardian: str) -> None:
    if read_identity(home, guardian) is None:
        raise _needs_identity(guardian)


def _needs_identity(guardian: str) -> OverseerError:
    return OverseerError(f"Guardian {guardian} needs a name and duty. Run legion --guardian {guardian} in a terminal.")


@contextmanager
def _claim_repository(repo: Path, home: Path, launch: Launch) -> Iterator[str]:
    if launch.had_scaffold and not (repo / ".legion").exists():
        raise OverseerError("this repository was dismissed during launch; run legion again")
    guardian = launch.guardian
    assigned = None
    if not launch.session_id:
        _repository.check_guardian_untracked(repo)
        assigned = _repository.read_guardian(repo, home)
        if assigned is None and launch.selection == "assigned":
            raise OverseerError(f"the assigned Guardian changed during launch; run {LAUNCH_OPTIONS}")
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
    if not launch.session_id and assigned is None:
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


def _admit_session(repo: Path, home: Path, launch: Launch, guardian: str, agent: Agent, unstarted: ExitStack) -> None:
    if launch.pairing is not None:
        return
    if not launch.session_id:
        launch.session_id = create_session(home, guardian, agent.tool, agent.id, repo).id
        unstarted.callback(_discard_unstarted_session, home, launch)
        if launch.thread:
            save_thread(home, launch.session_id, launch.thread)
        return
    session = read_session(home, launch.session_id)
    same_folder = _home.same_path(session.folder, _home.resolve_directory(repo))
    if session.guardian != guardian or session.tool != agent.tool or session.account != agent.id or not same_folder:
        raise OverseerError(f"session {session.id} changed during launch; run legion again")
    save_session(home, replace(session, last_used=max(session.last_used, datetime.now(UTC))))
    if launch.new_conversation and launch.thread:
        try:
            save_thread(home, session.id, launch.thread)
        except (OSError, ValueError) as error:
            click.echo(f"Could not record the new conversation for session {session.id}. {error}", err=True)


def _discard_unstarted_session(home: Path, launch: Launch) -> None:
    with FileLock(_home.guardians_lock(home)):
        session = read_session(home, launch.session_id)
        if session.last_used != session.created:
            return
        remove_unstarted_session(home, session.id)


def _announce_session(launch: Launch, connection: str, *, resumed: bool) -> None:
    if launch.pairing is None:
        click.echo(f"{'resuming' if resumed else 'starting'} overseer: {launch.account}, {connection}", err=True)
    if launch.session_id:
        click.echo(f"session {launch.session_id}", err=True)
    if launch.new_conversation:
        hint = get_tool(launch.tool).hooks.hint
        message = f"Session {launch.session_id} is opening a new conversation and keeps its title and handoff."
        click.echo(f"{message} {hint}" if hint else message, err=True)


def start_launch(repo: Path, launch: Launch, *, pairing_command: str = "this again", after_start: Callable[[], None] | None = None) -> int:
    launch.had_scaffold = launch.had_scaffold or (repo / ".legion").exists()
    home = Path(launch.home)
    lock = _home.guardians_lock(home)
    resumed = bool(launch.session_id)
    repository = _home.repo_key(repo)
    warnings: list[str] = []
    with ExitStack() as registration, ExitStack() as unstarted:
        with FileLock(lock):
            busy = {channel: row for row in _stop_event.awake_launches(home) for channel in row.channels}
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
                folders = _admit_channels(settings, agent, launch, home, busy, warnings)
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
            _admit_session(repo, home, launch, guardian, agent, unstarted)
            claimed = frozenset([launch.pairing[1]] if launch.pairing is not None else launch.channels.values())
            registration.enter_context(
                _stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=repository, session_id=launch.session_id, channels=claimed)
            )
            channel_kind, channel = next(iter(launch.channels.items()), ("", ""))
        for warning in warnings:
            click.echo(warning, err=True)
        connection = ", ".join(f"channel {name}" for name in launch.channels.values()) or "console only"
        _announce_session(launch, connection, resumed=resumed)
        context = GuardianLaunch(agent.tool, agent.id, launch.launch_id, guardian, _home.resolve_directory(repo), channel, channel_kind, launch.pairing, launch.session_id)
        if launch.session_id:
            registration.callback(Reads(home, context).discard)
        _announce_context_size(home, context)
        with ExitStack() as receivers:

            def prepare_session(environment: dict[str, str]) -> None:
                if not (launch_id := environment.get(LAUNCH_ID)):
                    return
                receipt = launch_path(home, launch_id)
                publish_launch(
                    receipt,
                    agent.tool,
                    agent.id,
                    guardian=guardian,
                    repo=repo,
                    channel=channel,
                    channel_kind=channel_kind,
                    pairing=launch.pairing,
                    session_id=launch.session_id,
                    thread=launch.thread,
                )
                registration.callback(receipt.unlink, missing_ok=True)
                if launch.pairing is not None:
                    kind, pairing_channel = launch.pairing
                    environment[PAIRING_KIND] = kind
                    environment[PAIRING] = pairing_channel
                    click.echo(f"starting pairing for channel {pairing_channel} on {launch.account}", err=True)
                else:
                    _refresh_telegram_menu(launch.channels.get("telegram"), home)
                _receivers.start_receivers(launch, repo, home, settings, folders, environment, receivers)

            def mark_started() -> None:
                unstarted.pop_all()
                if after_start is not None:
                    after_start()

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
                after_start=mark_started,
            )
    if launch.pairing is None:
        _report_launch_result(code, home, repo, agent, connection)
    return code


def _validate_project(project: Path) -> None:
    issues = _validate.project_issues(project)
    if issues:
        raise OverseerError("; ".join(issues))


def _prepare_repository(repo: Path) -> None:
    if repository_needs_setup(repo):
        for line in _repository.setup(repo, "private", None, None):
            click.echo(line)
    _validate_project(repo / _repository.PROJECT_FILE)


def check_pairing(settings: PersonalisationSettings, pair: str, kind: str, home: Path, guardian: str | None = None, *, new: bool = False) -> None:
    if not re.fullmatch(NAME_PATTERN, pair):
        raise OverseerError(f"id '{pair}' must match ^{NAME_PATTERN}$")
    _, state = _pairing_descriptor(kind)
    _check_pairing_rows(settings, kind, pair, guardian)
    _pairing_paths(home, state, pair)
    if new and _home.channel_folder(state.folder, pair, home).exists():
        raise OverseerError(f"channel {pair} already exists; enter an unused channel id")


def _pairing_agents(settings: PersonalisationSettings, required: str | None) -> list[Agent]:
    return [agent for agent in settings.agents if agent.tool == required and agent.provider is None and _leads(settings, agent)]


def check_pairing_account(settings: PersonalisationSettings, kind: str, account: str | None, tool: str | None) -> None:
    required = _channel._descriptor(kind).pairing_tool or ""
    if tool is not None and tool != required:
        raise OverseerError(f"pairing requires a {tool_label(required)} account")
    _require_overseer(required)
    if account is not None:
        _check_pairing_agent(_channel.require_agent(settings, account), required)
    elif not _pairing_agents(settings, required):
        raise OverseerError(f"pairing requires a {tool_label(required)} subscription account")


def guardian_name(home: Path, guardian: str) -> str:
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


def pairing_channels(settings: PersonalisationSettings, kind: str, home: Path) -> dict[str, str | None]:
    _, state = _pairing_descriptor(kind)
    channels: dict[str, str | None] = {row.id: guardian_name(home, row.guardian) for row in settings.channels if row.kind == kind}
    bound = {row.id for row in settings.channels}
    folder = _home.channel_folder(state.folder, "", home)
    if _home.owner_path_safe(folder, home) and folder.is_dir():
        for entry in folder.iterdir():
            if entry.name not in bound and re.fullmatch(NAME_PATTERN, entry.name) and not _home.is_reparse(entry) and entry.is_dir():
                channels[entry.name] = None
    return channels


def pairing_options(settings: PersonalisationSettings, guardian: str, account: str | None, tool: str | None) -> dict[str, str]:
    owned = {row.kind for row in settings.channels if row.guardian == guardian}
    return {
        descriptor.id: descriptor.pairing.label
        for descriptor in _channel.descriptors()
        if descriptor.pairing is not None
        and descriptor.id not in owned
        and tool in (None, descriptor.pairing_tool)
        and any(account is None or agent.id == account for agent in _pairing_agents(settings, descriptor.pairing_tool))
    }


def _report_launch_result(code: int, home: Path, repo: Path, agent: Agent, connection: str) -> None:
    if _stop_event.stop_raised(home):
        return
    if code:
        click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
    else:
        click.echo(f"launched {agent.id} ({agent.tool}) in {repo}, {connection}")


def check_launch_options(*, channels: tuple[str, ...], no_channel: bool, pair: str | None, kind: str | None) -> None:
    if pair is not None and (channels or no_channel):
        raise OverseerError("--pair cannot be combined with --channel or --no-channel")
    if pair is None and kind is not None:
        raise OverseerError("--kind requires --pair")
    if channels and no_channel:
        raise OverseerError("choose --channel or --no-channel, not both")


def launch_repository(repo: Path) -> Path:
    try:
        repo = _repository.code_root(repo)
    except _repository.RepositoryError:
        raise OverseerError("not a git repository; run legion inside one") from None
    project = repo / _repository.PROJECT_FILE
    if project.exists():
        _validate_project(project)
    return repo


def repository_needs_setup(repo: Path) -> bool:
    return any(not (repo / ".legion" / name).is_file() for name in _home.REQUIRED_FILES)


def prepare_launch(
    repo: Path,
    home: Path,
    settings: PersonalisationSettings,
    choice: GuardianChoice,
    *,
    account: str | None,
    picked_account: str | None = None,
    tool: str | None,
    channels: tuple[str, ...],
    arguments: tuple[str, ...],
    no_channel: bool,
    pairing: tuple[str, str] | None = None,
) -> Launch:
    guardian = choice.id
    _check_guardian(home, guardian, choice.profile)
    if choice.identity is None:
        require_identity(home, guardian)
    if pairing is not None:
        pairing_kind, pair = pairing
        _check_pairing_rows(settings, pairing_kind, pair, guardian)
        required = _channel._descriptor(pairing_kind).pairing_tool
        eligible = settings.model_copy(update={"agents": _pairing_agents(settings, required)})
        selected = _select(eligible, account or picked_account, required, (), guardian)
        launch = _launch(settings, selected, (), arguments, home, repo=repo, guardian=guardian, pairing=pairing)
    else:
        _check_requested_channels(home, settings, guardian, channels)
        try:
            selected = _select(settings, account or picked_account, tool, channels, guardian)
        except OverseerError as error:
            if error.accounts:
                eligible = {(agent.id, agent.tool) for agent in error.accounts}
                for session in list_sessions(home, lambda _warning: None):
                    if session.guardian == guardian and (session.account, session.tool) in eligible and _home.same_path(session.folder, repo):
                        error.last = session.account
                        break
            raise
        launch = _launch_with_channels(repo, home, settings, selected, guardian, channels, arguments, no_channel=no_channel)
    launch.selection, launch.profile, launch.identity = choice.selection, choice.profile, choice.identity
    return launch


def continue_session(
    home: Path,
    session_id: str,
    *,
    after_start: Callable[[], None] | None = None,
    confirm_setup: Callable[[], bool] | None = None,
    channels: tuple[str, ...] = (),
    no_channel: bool = False,
    arguments: tuple[str, ...] = (),
) -> int | None:
    session_id = session_id.lower()
    if not SHORT_ID.fullmatch(session_id):
        raise OverseerError("Use the four-character short ID shown in the session list.")
    try:
        session = read_session(home, session_id)
    except ValueError:
        raise OverseerError(f"Session {session_id} is missing or unreadable, so check the short ID in the session list.") from None
    try:
        folder = _home.resolve_directory(session.folder)
        if not folder.is_dir() or not _home.same_path(folder, session.folder):
            raise OSError
        repo = _repository.code_root(folder)
    except (OSError, RuntimeError):
        raise OverseerError(f"The repository for session {session_id} is unavailable, so restore its original folder.") from None
    if not _home.same_path(repo, folder):
        raise OverseerError(f"The repository for session {session_id} is unavailable, so restore its original folder.")
    project = repo / _repository.PROJECT_FILE
    if project.exists():
        _validate_project(project)
    settings = _settings_io.load_or_empty(home)
    agent = next((item for item in settings.agents if item.id == session.account and item.tool == session.tool), None)
    if agent is None or not _leads(settings, agent):
        raise OverseerError(f"Account {session.account} for session {session_id} is unavailable, so restore it before continuing.")
    if not _home.guardian_profile(home, session.guardian).is_file():
        raise OverseerError(f"Guardian {session.guardian} for session {session_id} is missing, so restore the Guardian or choose New session.")
    require_identity(home, session.guardian)
    thread = ""
    with suppress(ValueError):
        thread = read_thread(home, session_id)
    planned, words = _session_plan(agent, thread, home)
    resume = bool(thread and planned == thread and words)
    _check_requested_channels(home, settings, session.guardian, channels)
    launch = _launch_with_channels(repo, home, settings, agent, session.guardian, channels, arguments, no_channel=no_channel, session_id=session_id, resume_args=words)
    launch.thread = planned
    launch.new_conversation = not resume
    launch.had_scaffold = (repo / ".legion").exists()
    launch.setup_project = repository_needs_setup(repo)
    if launch.setup_project:
        if confirm_setup is None:
            raise OverseerError(SETUP_QUESTION)
        if not confirm_setup():
            return None
    return start_launch(repo, launch, after_start=after_start)


def _launch_with_channels(
    repo: Path,
    home: Path,
    settings: PersonalisationSettings,
    agent: Agent,
    guardian: str,
    channels: tuple[str, ...],
    arguments: tuple[str, ...],
    *,
    no_channel: bool,
    session_id: str = "",
    resume_args: list[str] | None = None,
) -> Launch:
    required_channels = list(channels)
    if not no_channel:
        channels = tuple(dict.fromkeys((*channels, *_default_channel(settings, agent, guardian))))
    launch = _launch(settings, agent, channels, arguments, home, repo=repo, guardian=guardian, session_id=session_id, resume_args=resume_args)
    launch.required_channels = required_channels
    return launch
