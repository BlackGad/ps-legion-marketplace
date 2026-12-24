# Account eligibility and overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

import click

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
from legion.core._output import error_line
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
)
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launch import run_account
from legion.services.channels import (
    _channel,
    _receivers,
)
from legion.services.context._context import overseer_pack
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._overseer_error import OverseerError
from legion.services.sessions._reads import Reads
from legion.services.stores import Stores

from legion.services.accounts._overseer_eligibility import can_lead, require_overseer
from legion.services.channels._launch_channels import (
    CHANNEL_CHANGED,
    admit_channels,
    default_channels,
    owned_channel,
    refresh_telegram_menu,
)
from legion.services.channels._pairing import (
    admit_pairing,
    check_pairing_rows,
    create_pairing_folder,
    pairing_agents,
)
from legion.services.launch._account_choice import continuation_accounts, select_account
from legion.services.launch._request import Launch
from legion.services.launch._session import admit_session, announce_session, session_plan

PARENT_VARIABLES = {"NO_COLOR", "LEGION_ROLE", "LEGION_TASK"}
# An agent's tool shell reports TERM=dumb; a real terminal keeps its own TERM so the session gets its colours.
AGENT_TERMINALS = {"", "dumb"}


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
    new_thread, session_args = ("", resume_args) if resume_args is not None else session_plan(agent, "", home)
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
        binding = owned_channel(settings, channel_id, guardian)
        descriptor = _channel.channel_descriptor(binding.kind)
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
    integrations = [_channel.channel_descriptor(kind).tools[tool] for kind in kinds]
    attach = [arg for ref in integrations for arg in ref.attach]
    separator = next((ref.prompt_separator for ref in integrations if ref.prompt_separator), None)
    prompt = "finish channel pairing" if launch.pairing is not None else "start overseer"
    return [*launch.arguments, *attach, *get_tool(tool).overseer_args, *([separator] if separator else []), prompt]


def _environment() -> dict[str, str]:
    return {name: value for name, value in _run.launch_environment().items() if name.upper() not in PARENT_VARIABLES and not (name.upper() == "TERM" and value in AGENT_TERMINALS)}


def _announce_context_size(stores: Stores, context: GuardianLaunch) -> None:
    try:
        warning = overseer_pack(stores, context).size_warning
    except Exception:
        return  # The size preview must not prevent a session from starting.
    if warning:
        click.echo(warning, err=True)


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
            require_overseer(agent.tool)
            folders = admit_channels(settings, agent, launch.channels, home, warnings, tool=launch.tool, guardian=guardian, required_channels=launch.required_channels)
            if launch.pairing is not None:
                kind, channel = launch.pairing
                token, ready = admit_pairing(settings, agent, home, guardian, kind, channel, registration)
                if ready:
                    folders[kind] = token.parent
                else:
                    needs_token = kind, token
        if needs_token is not None:
            kind, token = needs_token
            create_pairing_folder(kind, token, pairing_command)
            return 0
        admit_session(repo, launch, guardian, agent, unstarted, sessions=stores.sessions)
        GuardianLaunchChoice(stores.guardians).check_choice(guardian, None)
        _stop_event.discard_crashed_launches(home)
        registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=_home.repo_key(repo)))
        channel_kind, channel = next(iter(launch.channels.items()), ("", ""))
        for warning in warnings:
            click.echo(warning, err=True)
        connection = ", ".join(f"channel {name}" for name in launch.channels.values()) or "console only"
        announce_session(launch, connection, resumed=resumed)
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
                    refresh_telegram_menu(launch.channels.get("telegram"), home)
                _receivers.start_receivers(launch.tool, launch.channels, launch.launch_id, repo, home, settings, folders, environment, receivers)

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


def _report_launch_result(code: int, home: Path, repo: Path, agent: Agent, connection: str) -> None:
    if _stop_event.stop_raised(home):
        return
    if code:
        click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
    else:
        click.echo(f"launched {agent.id} ({agent.tool}) in {repo}, {connection}")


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
        check_pairing_rows(settings, pairing_kind, pair, guardian)
        required = _channel.channel_descriptor(pairing_kind).pairing_tool
        eligible = settings.model_copy(update={"agents": pairing_agents(settings, required)})
        selected = select_account(eligible, account or picked_account, required, (), guardian)
        launch = _launch(settings, selected, (), arguments, home, repo=repo, guardian=guardian, pairing=pairing)
    else:
        try:
            selected = select_account(settings, account or picked_account, tool, channels, guardian)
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
    if agent is None or not can_lead(settings, agent):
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
    planned, words = session_plan(agent, thread, home)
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
        channels = tuple(dict.fromkeys((*channels, *default_channels(settings, agent, guardian))))
    launch = _launch(settings, agent, channels, arguments, home, repo=repo, guardian=guardian, session_id=session_id, resume_args=resume_args)
    launch.required_channels = required_channels
    return launch
