from contextlib import ExitStack, suppress

import click

from legion.core import _home, _settings_io
from legion.core._launch_record import SHORT_ID
from legion.core._settings_models import Agent
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._overseer_eligibility import can_lead
from legion.services.channels import _channel
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch._account_choice import continuation_accounts
from legion.services.launch._plan import LaunchPlan, build_plan
from legion.services.launch._request import LaunchRequest
from legion.services.sessions._session_store import SessionStore
from legion.services.stores import Stores


def admit_session(launch: LaunchPlan, agent: Agent, unstarted: ExitStack, *, sessions: SessionStore) -> None:
    if launch.pairing is not None:
        return
    if not launch.session_id:
        session = sessions.create_session(launch.guardian, agent.tool, agent.id, launch.folder, thread=launch.thread)
        launch.session_id = session.id
        launch.conversation_id = session.conversations[0].id
        unstarted.callback(sessions.discard_unstarted_session, session)
    elif not launch.conversation_id:
        conversation = sessions.create_conversation(launch.session_id, agent.tool, agent.id, launch.folder, thread=launch.thread)
        launch.conversation_id = conversation.id
        unstarted.callback(sessions.discard_unstarted_conversation, launch.session_id, conversation)


def announce_session(launch: LaunchPlan, connection: str, *, resumed: bool) -> None:
    if launch.pairing is None:
        click.echo(f"{'resuming' if resumed else 'starting'} overseer: {launch.account}, {connection}", err=True)
    if launch.session_id:
        click.echo(f"session {launch.session_id}", err=True)
    if launch.new_conversation:
        hint = get_tool(launch.tool).hooks.hint
        message = f"Session {launch.session_id} is opening a new conversation and keeps its title and handoff."
        click.echo(f"{message} {hint}" if hint else message, err=True)


def prepare_continuation(request: LaunchRequest, stores: Stores) -> LaunchPlan:
    home = stores.home
    assert request.session_id is not None
    session_id = request.session_id.lower()
    if not SHORT_ID.fullmatch(session_id):
        raise OverseerError("Use the four-character short ID shown in the session list.")
    try:
        session = stores.sessions.read(session_id, warn=lambda message: click.echo(f"warning: {message}", err=True))
    except ValueError:
        raise OverseerError(f"Session {session_id} is missing or unreadable, so check the short ID in the session list.") from None
    latest = session.latest
    account = request.account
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
    current = _home.resolve_directory(request.folder)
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
    return build_plan(request, settings, agent, home, folder=repo, guardian=session.guardian, session_id=session_id, conversation=conversation)
