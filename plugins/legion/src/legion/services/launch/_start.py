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
    OVERSEER_WINDOW,
    PAIRING,
    PAIRING_KIND,
    GuardianLaunch,
)
from legion.core._launch_writer import publish_launch
from legion.core._output import error_line
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.services.accounts._accounts import AccountError, require_agent
from legion.services.accounts._launch import run_account
from legion.services.accounts._overseer_eligibility import require_overseer
from legion.services.channels import _launch_channels, _receivers
from legion.services.channels._pairing import admit_pairing, create_pairing_folder
from legion.services.context._context import overseer_pack
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch._plan import LaunchPlan
from legion.services.launch._session import admit_session, announce_session
from legion.services.launch._window import window_plan
from legion.services.sessions._reads import Reads
from legion.services.stores import Stores

PARENT_VARIABLES = {"NO_COLOR", "LEGION_ROLE", "LEGION_TASK"}
# An agent's tool shell reports TERM=dumb; a real terminal keeps its own TERM so the session gets its colours.
AGENT_TERMINALS = {"", "dumb"}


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


def _launch_account(launch: LaunchPlan, settings: PersonalisationSettings) -> Agent:
    try:
        agent = require_agent(settings, launch.account, launch.tool)
    except AccountError:
        if launch.channels:
            raise OverseerError(_launch_channels.CHANNEL_CHANGED) from None
        raise
    require_overseer(agent.tool)
    return agent


def start_launch(launch: LaunchPlan, *, pairing_command: str = "this again", after_start: Callable[[], None] | None = None, stores: Stores) -> int:
    repo, guardian = launch.folder, launch.guardian
    home = stores.home
    resumed = bool(launch.session_id)
    with ExitStack() as registration, ExitStack() as unstarted:
        pairing = launch.pairing
        needs_token = None
        with _launch_identity(launch, guardians=stores.guardians):
            settings = _settings_io.load(home)
            agent = _launch_account(launch, settings)
            admitted = _launch_channels.admit_channels(settings, agent, launch.channels, home, tool=launch.tool, guardian=guardian, required_channels=tuple(launch.required_channels))
            if pairing is not None:
                admission = admit_pairing(settings, agent, home, guardian, pairing, registration)
                if admission.ready:
                    admitted.folders[pairing.kind] = admission.token.parent
                else:
                    needs_token = admission.token
            window = window_plan(launch, agent, settings, home, admitted.channels) if needs_token is None else None
        if pairing is not None and needs_token is not None:
            create_pairing_folder(pairing.kind, needs_token, pairing_command)
            return 0
        assert window is not None
        new_conversation = resumed and not (launch.thread and window.thread == launch.thread)
        replaces_thread = bool(launch.conversation_id and new_conversation and window.thread)
        launch = replace(launch, thread=window.thread or "")
        launch = admit_session(launch, agent, unstarted, sessions=stores.sessions)
        GuardianLaunchChoice(stores.guardians).check_choice(guardian, None)
        _stop_event.discard_crashed_launches(home)
        registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=_home.repo_key(repo)))
        channel_kind, channel = next(iter(admitted.channels.items()), ("", ""))
        for warning in admitted.warnings:
            click.echo(warning, err=True)
        connection = ", ".join(f"channel {name}" for name in admitted.channels.values()) or "console only"
        announce_session(launch, connection, resumed=resumed, new_conversation=new_conversation)
        context = GuardianLaunch(
            agent.tool,
            agent.id,
            launch.launch_id,
            guardian,
            repo,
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
                if not environment.get(LAUNCH_ID):
                    return
                receipt = publish_launch(home, context)
                registration.callback(receipt.unlink, missing_ok=True)
                if pairing is not None:
                    environment[PAIRING_KIND] = pairing.kind
                    environment[PAIRING] = pairing.channel
                    click.echo(f"starting pairing for channel {pairing.channel} on {launch.account}", err=True)
                else:
                    environment[OVERSEER_WINDOW] = context.launch_id
                _receivers.start_receivers(context, home, settings, admitted.channels, admitted.folders, environment, receivers)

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
                window.args,
                home,
                cwd=repo,
                environment=_environment(),
                guardian=guardian,
                launch_id=launch.launch_id,
                channels=admitted.folders,
                before_start=prepare_session,
                after_start=mark_started,
            )
    if pairing is None and not _stop_event.stop_raised(home):
        message = error_line(f"the launch failed with exit code {code}") if code else f"launched {agent.id} ({agent.tool}) in {repo}, {connection}"
        click.echo(message, err=bool(code))
    return code
