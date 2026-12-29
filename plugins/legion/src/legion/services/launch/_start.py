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
    GuardianLaunch,
)
from legion.core._launch_writer import publish_launch
from legion.core._output import error_line
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.services.accounts._accounts import require_agent
from legion.services.accounts._launch import run_account
from legion.services.accounts._overseer_eligibility import require_overseer
from legion.services.context._context import overseer_pack
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.guardians._guardian_store import GuardianStore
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
    agent = require_agent(settings, launch.account, launch.tool)
    require_overseer(agent.tool)
    return agent


def start_launch(launch: LaunchPlan, *, after_start: Callable[[], None] | None = None, stores: Stores) -> int:
    repo, guardian = launch.folder, launch.guardian
    home = stores.home
    resumed = bool(launch.session_id)
    with ExitStack() as registration, ExitStack() as unstarted:
        with _launch_identity(launch, guardians=stores.guardians):
            settings = _settings_io.load(home)
            agent = _launch_account(launch, settings)
            window = window_plan(launch, agent, settings, home)
        new_conversation = resumed and not (launch.thread and window.thread == launch.thread)
        replaces_thread = bool(launch.conversation_id and new_conversation and window.thread)
        launch = replace(launch, thread=window.thread or "")
        launch = admit_session(launch, agent, unstarted, sessions=stores.sessions)
        GuardianLaunchChoice(stores.guardians).check_choice(guardian, None)
        _stop_event.discard_crashed_launches(home)
        registration.enter_context(_stop_event.registered(home, account=(agent.tool, agent.id), launch_id=launch.launch_id, guardian=guardian, repo=_home.repo_key(repo)))
        announce_session(launch, resumed=resumed, new_conversation=new_conversation)
        context = GuardianLaunch(
            agent.tool,
            agent.id,
            launch.launch_id,
            guardian,
            repo,
            launch.session_id,
            thread=launch.thread,
            conversation_id=launch.conversation_id,
            story_on=settings.guardian_story,
        )
        if launch.session_id:
            registration.callback(Reads(stores.sessions, context).discard)
        _announce_context_size(stores, context)

        def prepare_session(environment: dict[str, str]) -> None:
            if not environment.get(LAUNCH_ID):
                return
            receipt = publish_launch(home, context)
            registration.callback(receipt.unlink, missing_ok=True)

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
            before_start=prepare_session,
            after_start=mark_started,
        )
    if not _stop_event.stop_raised(home):
        message = error_line(f"the launch failed with exit code {code}") if code else f"launched {agent.id} ({agent.tool}) in {repo}"
        click.echo(message, err=bool(code))
    return code
