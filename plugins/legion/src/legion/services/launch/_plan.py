import uuid
from dataclasses import dataclass, field
from pathlib import Path

from legion.core._settings_models import Agent, PersonalisationSettings
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.launch._account_choice import select_account
from legion.services.launch._request import LaunchRequest
from legion.services.sessions._conversation import Conversation
from legion.services.stores import Stores


@dataclass(frozen=True)
class LaunchPlan:
    folder: Path
    account: str
    arguments: list[str]
    guardian: str
    tool: str
    profile: str | None = None
    identity: Guardian | None = None
    session_id: str = ""
    conversation_id: str = ""
    thread: str = ""
    launch_id: str = field(default_factory=lambda: uuid.uuid4().hex)


def build_plan(
    request: LaunchRequest,
    agent: Agent,
    *,
    folder: Path,
    guardian: str,
    choice: GuardianChoice | None = None,
    session_id: str = "",
    conversation: Conversation | None = None,
) -> LaunchPlan:
    return LaunchPlan(
        folder,
        agent.id,
        request.arguments,
        guardian,
        tool=agent.tool,
        profile=choice.profile if choice else None,
        identity=choice.identity if choice else None,
        session_id=session_id,
        conversation_id=conversation.id if conversation else "",
        thread=conversation.thread if conversation else "",
    )


def prepare_launch(request: LaunchRequest, choice: GuardianChoice, stores: Stores, settings: PersonalisationSettings) -> LaunchPlan:
    GuardianLaunchChoice(stores.guardians).choose(choice)
    selected = select_account(request, settings, stores, choice.id)
    return build_plan(request, selected, folder=request.folder, guardian=choice.id, choice=choice)
