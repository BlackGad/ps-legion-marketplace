# Account eligibility and overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

from contextlib import ExitStack
from pathlib import Path

import click

from legion.core import (
    _home,
)
from legion.core._settings_models import (
    Agent,
)
from legion.core._skill_limits import load_skill
from legion.services.accounts._accounts import get_tool
from legion.services.sessions._session_store import SessionStore

from legion.services.launch._request import Launch


def session_plan(agent: Agent, saved: str, home: Path) -> tuple[str, list[str]]:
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


def admit_session(repo: Path, launch: Launch, guardian: str, agent: Agent, unstarted: ExitStack, *, sessions: SessionStore) -> None:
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


def announce_session(launch: Launch, connection: str, *, resumed: bool) -> None:
    if launch.pairing is None:
        click.echo(f"{'resuming' if resumed else 'starting'} overseer: {launch.account}, {connection}", err=True)
    if launch.session_id:
        click.echo(f"session {launch.session_id}", err=True)
    if launch.new_conversation:
        hint = get_tool(launch.tool).hooks.hint
        message = f"Session {launch.session_id} is opening a new conversation and keeps its title and handoff."
        click.echo(f"{message} {hint}" if hint else message, err=True)
