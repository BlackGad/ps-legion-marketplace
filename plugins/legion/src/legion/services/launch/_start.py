from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace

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
    GuardianLaunch,
    launch_path,
)
from legion.core._launch_writer import publish_launch
from legion.core._output import error_line
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launch import run_account
from legion.services.channels import _channel, _launch_channels, _receivers
from legion.services.channels._pairing import admit_pairing, create_pairing_folder
from legion.services.context._context import overseer_pack
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._overseer_error import OverseerError
from legion.services.sessions._reads import Reads
from legion.services.stores import Stores
from legion.services.accounts._overseer_eligibility import require_overseer
from legion.services.launch._plan import LaunchPlan
from legion.services.launch._session import admit_session, announce_session

PARENT_VARIABLES = {"NO_COLOR", "LEGION_ROLE", "LEGION_TASK"}
# An agent's tool shell reports TERM=dumb; a real terminal keeps its own TERM so the session gets its colours.
AGENT_TERMINALS = {"", "dumb"}


def _launch_arguments(launch: LaunchPlan, tool: str) -> list[str]:
    kinds = [launch.pairing.kind] if launch.pairing is not None else launch.channels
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
def _launch_identity(launch: LaunchPlan, *, guardians: GuardianStore) -> Iterator[None]:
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


def start_launch(launch: LaunchPlan, *, pairing_command: str = "this again", after_start: Callable[[], None] | None = None, stores: Stores) -> int:
    repo, guardian = launch.folder, launch.guardian
    home = stores.home
    resumed = bool(launch.session_id)
    replaces_thread = bool(launch.conversation_id and launch.new_conversation and launch.thread)
    warnings: list[str] = []
    with ExitStack() as registration, ExitStack() as unstarted:
        pairing = launch.pairing
        needs_token = None
        with _launch_identity(launch, guardians=stores.guardians):
            settings = _settings_io.load(home)
            try:
                agent = _channel.require_agent(settings, launch.account)
            except _channel.ChannelError:
                if launch.channels:
                    raise OverseerError(_launch_channels.CHANNEL_CHANGED) from None
                raise
            require_overseer(agent.tool)
            folders = _launch_channels.admit_channels(settings, agent, launch.channels, home, warnings, tool=launch.tool, guardian=guardian, required_channels=launch.required_channels)
            if pairing is not None:
                admission = admit_pairing(settings, agent, home, guardian, pairing, registration)
                if admission.ready:
                    folders[pairing.kind] = admission.token.parent
                else:
                    needs_token = admission.token
        if pairing is not None and needs_token is not None:
            create_pairing_folder(pairing.kind, needs_token, pairing_command)
            return 0
        admit_session(launch, agent, unstarted, sessions=stores.sessions)
        GuardianLaunchChoice(stores.guardians).check_choice(guardian, None)
        _stop_event.discard_crashed_launches(home)
        registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=_home.repo_key(repo)))
        channel_kind, channel = next(iter(launch.channels.items()), ("", ""))
        for warning in warnings:
            click.echo(warning, err=True)
        connection = ", ".join(f"channel {name}" for name in launch.channels.values()) or "console only"
        announce_session(launch, connection, resumed=resumed)
        context = GuardianLaunch(
            agent.tool,
            agent.id,
            launch.launch_id,
            guardian,
            _home.resolve_directory(repo),
            channel,
            channel_kind,
            pairing,
            launch.session_id,
            thread=launch.thread,
            conversation_id=launch.conversation_id,
        )
        if launch.session_id:
            registration.callback(Reads(stores.sessions, context).discard)
        _announce_context_size(stores, context)
        with ExitStack() as receivers:

            def prepare_session(environment: dict[str, str]) -> None:
                if not (launch_id := environment.get(LAUNCH_ID)):
                    return
                receipt = launch_path(home, launch_id)
                pending = replace(context, repo=repo)
                publish_launch(receipt, replace(pending, launch_id=launch_id))
                registration.callback(receipt.unlink, missing_ok=True)
                if pairing is not None:
                    environment[PAIRING_KIND] = pairing.kind
                    environment[PAIRING] = pairing.channel
                    click.echo(f"starting pairing for channel {pairing.channel} on {launch.account}", err=True)
                else:
                    _launch_channels.refresh_telegram_menu(launch.channels.get("telegram"), home)
                _receivers.start_receivers(pending, home, settings, folders, environment, receivers)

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
    if pairing is None and not _stop_event.stop_raised(home):
        message = error_line(f"the launch failed with exit code {code}") if code else f"launched {agent.id} ({agent.tool}) in {repo}, {connection}"
        click.echo(message, err=bool(code))
    return code
