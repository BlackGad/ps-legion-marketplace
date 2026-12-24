# Account eligibility and overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import click
from filelock import FileLock, Timeout

from legion.core import (
    _home,
    _run,
    _settings_io,
    _stop_event,
)
from legion.core._launch_record import (
    LAUNCH_ID,
    PAIRING,
    PAIRING_KIND,
    SHORT_ID,
    GuardianLaunch,
    launch_path,
    publish_launch,
)
from legion.core._output import NO_ACCOUNTS, error_line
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
from legion.services.context._context import overseer_pack
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._overseer_error import OverseerError
from legion.services.sessions._reads import Reads
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores

LAUNCH_OPTIONS = "legion --guardian <id> --account <id>"
PARENT_VARIABLES = {"NO_COLOR", "LEGION_ROLE", "LEGION_TASK"}
# An agent's tool shell reports TERM=dumb; a real terminal keeps its own TERM so the session gets its colours.
AGENT_TERMINALS = {"", "dumb"}
CHANNEL_CHANGED = "channel settings changed since this launch was prepared; run legion again"


@dataclass
class Launch:
    account: str
    arguments: list[str]
    guardian: str
    tool: str = ""
    profile: str | None = None
    identity: Guardian | None = None
    session_id: str = ""
    conversation_id: str = ""
    thread: str = ""
    new_conversation: bool = False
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


def continuation_accounts(settings: PersonalisationSettings, account: str, tool: str) -> list[Agent]:
    return [agent for agent in settings.agents if (agent.id != account or agent.tool != tool) and _leads(settings, agent)]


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
    launch = Launch(
        account=agent.id,
        tool=agent.tool,
        arguments=session_args,
        guardian=guardian,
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


def _admit_channels(settings: PersonalisationSettings, agent: Agent, launch: Launch, home: Path, warnings: list[str]) -> dict[str, Path]:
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


def _environment() -> dict[str, str]:
    return {name: value for name, value in _run.launch_environment().items() if name.upper() not in PARENT_VARIABLES and not (name.upper() == "TERM" and value in AGENT_TERMINALS)}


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


def _announce_context_size(stores: Stores, context: GuardianLaunch) -> None:
    try:
        warning = overseer_pack(stores, context).size_warning
    except Exception:
        return  # The size preview must not prevent a session from starting.
    if warning:
        click.echo(warning, err=True)


def _admit_session(repo: Path, launch: Launch, guardian: str, agent: Agent, unstarted: ExitStack, *, sessions: SessionStore) -> None:
    if launch.pairing is not None:
        return
    if not launch.session_id:
        session = sessions.create_session(guardian, agent.tool, agent.id, repo, thread=launch.thread)
        launch.session_id = session.id
        launch.conversation_id = session.conversations[0].id
        unstarted.callback(sessions.discard_unstarted_session, session)
    elif not launch.conversation_id:
        conversation = sessions.create_conversation(launch.session_id, agent.tool, agent.id, repo, thread=launch.thread)
        launch.conversation_id = conversation.id
        unstarted.callback(sessions.discard_unstarted_conversation, launch.session_id, conversation)


def _announce_session(launch: Launch, connection: str, *, resumed: bool) -> None:
    if launch.pairing is None:
        click.echo(f"{'resuming' if resumed else 'starting'} overseer: {launch.account}, {connection}", err=True)
    if launch.session_id:
        click.echo(f"session {launch.session_id}", err=True)
    if launch.new_conversation:
        hint = get_tool(launch.tool).hooks.hint
        message = f"Session {launch.session_id} is opening a new conversation and keeps its title and handoff."
        click.echo(f"{message} {hint}" if hint else message, err=True)


@contextmanager
def _launch_identity(launch: Launch, *, guardians: GuardianStore) -> Iterator[None]:
    selection = GuardianLaunchChoice(guardians)
    guardian = launch.guardian
    existing = selection.read_identity(guardian, profile=launch.profile)
    identity = launch.identity
    if existing is None and identity is None:
        raise selection.missing_identity(guardian)
    yield
    if existing is None and identity is not None:
        if launch.profile is None:
            guardians.save_guardian(identity)
        else:
            guardians.create_guardian(identity, launch.profile)


def start_launch(repo: Path, launch: Launch, *, pairing_command: str = "this again", after_start: Callable[[], None] | None = None, stores: Stores) -> int:
    guardian = launch.guardian
    home = stores.home
    resumed = bool(launch.session_id)
    replaces_thread = bool(launch.conversation_id and launch.new_conversation and launch.thread)
    warnings: list[str] = []
    with ExitStack() as registration, ExitStack() as unstarted:
        needs_token = None
        with _launch_identity(launch, guardians=stores.guardians):
            settings = _settings_io.load(home)
            try:
                agent = _channel.require_agent(settings, launch.account)
            except _channel.ChannelError:
                if launch.channels:
                    raise OverseerError(CHANNEL_CHANGED) from None
                raise
            _require_overseer(agent.tool)
            folders = _admit_channels(settings, agent, launch, home, warnings)
            if launch.pairing is not None:
                kind, channel = launch.pairing
                token, ready = _admit_pairing(settings, agent, home, guardian, kind, channel, registration)
                if ready:
                    folders[kind] = token.parent
                else:
                    needs_token = kind, token
        if needs_token is not None:
            kind, token = needs_token
            _create_pairing_folder(kind, token, pairing_command)
            return 0
        _admit_session(repo, launch, guardian, agent, unstarted, sessions=stores.sessions)
        GuardianLaunchChoice(stores.guardians).check_choice(guardian, None)
        _stop_event.discard_crashed_launches(home)
        registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=_home.repo_key(repo)))
        channel_kind, channel = next(iter(launch.channels.items()), ("", ""))
        for warning in warnings:
            click.echo(warning, err=True)
        connection = ", ".join(f"channel {name}" for name in launch.channels.values()) or "console only"
        _announce_session(launch, connection, resumed=resumed)
        context = GuardianLaunch(
            agent.tool, agent.id, launch.launch_id, guardian, _home.resolve_directory(repo), channel, channel_kind, launch.pairing, launch.session_id, conversation_id=launch.conversation_id
        )
        if launch.session_id:
            registration.callback(Reads(stores.sessions, context).discard)
        _announce_context_size(stores, context)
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
                    conversation_id=launch.conversation_id,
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
                if replaces_thread:
                    with suppress(OSError, ValueError):
                        stores.sessions.save_conversation_thread(launch.session_id, launch.conversation_id, launch.thread)
                stores.sessions.touch_conversation(launch.session_id, launch.conversation_id)
                if after_start is not None:
                    after_start()

            code = run_account(
                agent,
                _launch_arguments(launch, agent.tool),
                home,
                cwd=repo,
                environment=_environment(),
                guardian=guardian,
                launch_id=launch.launch_id,
                channels=folders,
                before_start=prepare_session,
                after_start=mark_started,
            )
    if launch.pairing is None:
        _report_launch_result(code, home, repo, agent, connection)
    return code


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


def pairing_channels(settings: PersonalisationSettings, kind: str, guardians: GuardianStore) -> dict[str, str | None]:
    home = guardians.home
    _, state = _pairing_descriptor(kind)
    channels: dict[str, str | None] = {row.id: guardians.guardian_name(row.guardian) for row in settings.channels if row.kind == kind}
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


def launch_folder(path: Path) -> Path:
    folder = _home.resolve_directory(path)
    if not folder.is_dir():
        raise OverseerError(f"Choose an existing folder: {path}")
    return folder


def prepare_launch(
    repo: Path,
    stores: Stores,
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
    home = stores.home
    guardian = choice.id
    GuardianLaunchChoice(stores.guardians).choose(choice)
    if pairing is not None:
        pairing_kind, pair = pairing
        _check_pairing_rows(settings, pairing_kind, pair, guardian)
        required = _channel._descriptor(pairing_kind).pairing_tool
        eligible = settings.model_copy(update={"agents": _pairing_agents(settings, required)})
        selected = _select(eligible, account or picked_account, required, (), guardian)
        launch = _launch(settings, selected, (), arguments, home, repo=repo, guardian=guardian, pairing=pairing)
    else:
        try:
            selected = _select(settings, account or picked_account, tool, channels, guardian)
        except OverseerError as error:
            if error.accounts:
                eligible = {(agent.id, agent.tool) for agent in error.accounts}
                previous = (
                    conversation
                    for session in stores.sessions.list_sessions(lambda _warning: None)
                    if session.guardian == guardian
                    for conversation in session.conversations
                    if (conversation.account, conversation.tool) in eligible and _home.same_path(conversation.folder, repo)
                )
                if last := max(previous, key=lambda item: item.last_activity, default=None):
                    error.last = last.account
            raise
        launch = _launch_with_channels(repo, home, settings, selected, guardian, channels, arguments, no_channel=no_channel)
    launch.profile, launch.identity = choice.profile, choice.identity
    return launch


def continue_session(
    stores: Stores,
    session_id: str,
    *,
    folder: Path | None = None,
    account: Agent | str | None = None,
    after_start: Callable[[], None] | None = None,
    channels: tuple[str, ...] = (),
    no_channel: bool = False,
    arguments: tuple[str, ...] = (),
) -> int:
    home = stores.home
    session_id = session_id.lower()
    if not SHORT_ID.fullmatch(session_id):
        raise OverseerError("Use the four-character short ID shown in the session list.")
    try:
        session = stores.sessions.read(session_id, warn=lambda message: click.echo(f"warning: {message}", err=True))
    except ValueError:
        raise OverseerError(f"Session {session_id} is missing or unreadable, so check the short ID in the session list.") from None
    latest = session.latest
    settings = _settings_io.load_or_empty(home)
    if isinstance(account, str):
        account = _channel.require_agent(settings, account)
    choice = account or latest
    account_id = account.id if account else latest.account if latest else ""
    tool = choice.tool if choice else ""
    agent = next((item for item in settings.agents if item.id == account_id and item.tool == tool), None)
    if agent is None or not _leads(settings, agent):
        message = f"Account {account_id} for session {session_id} is unavailable." if account_id else f"Choose an account for session {session_id}."
        raise OverseerError(message, accounts=continuation_accounts(settings, account_id, tool))
    conversation = next((item for item in session.conversations if item.account == agent.id and item.tool == agent.tool), None)
    current = _home.resolve_directory(folder or Path.cwd())
    repo = current
    for previous in (conversation, latest):
        if previous is not None:
            with suppress(OSError, RuntimeError):
                resolved = _home.resolve_directory(previous.folder)
                if _home.same_path(resolved, previous.folder) and resolved.is_dir():
                    repo = resolved
                    break
    if conversation is not None and not _home.same_path(conversation.folder, repo):
        place = "the current folder" if _home.same_path(repo, current) else str(repo)
        click.echo(f"The saved folder for session {session_id} is unavailable, so Legion is starting a new conversation in {place}.", err=True)
        conversation = None
    if not stores.guardians.guardian_profile(session.guardian).is_file():
        raise OverseerError(f"Guardian {session.guardian} for session {session_id} is missing, so restore the Guardian or choose New session.")
    GuardianLaunchChoice(stores.guardians).require_identity(session.guardian)
    thread = conversation.thread if conversation else ""
    planned, words = _session_plan(agent, thread, home)
    resume = bool(thread and planned == thread and words)
    launch = _launch_with_channels(repo, home, settings, agent, session.guardian, channels, arguments, no_channel=no_channel, session_id=session_id, resume_args=words)
    if conversation is not None:
        launch.conversation_id = conversation.id
    launch.thread = planned
    launch.new_conversation = not resume
    return start_launch(repo, launch, after_start=after_start, stores=stores)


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
