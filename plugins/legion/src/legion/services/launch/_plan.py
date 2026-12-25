import uuid
from dataclasses import dataclass, field
from pathlib import Path

from legion.core import _home
from legion.core._launch_record import Pairing
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.core._skill_limits import load_skill
from legion.services.accounts._accounts import get_tool
from legion.services.channels import _channel
from legion.services.channels._launch_channels import default_channels, owned_channel
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._guardian_launch_choice import GuardianLaunchChoice
from legion.services.guardians._overseer_error import OverseerError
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
    new_conversation: bool = False
    channels: dict[str, str] = field(default_factory=dict)
    required_channels: list[str] = field(default_factory=list)
    pairing: Pairing | None = None
    launch_id: str = field(default_factory=lambda: uuid.uuid4().hex)


def _session_plan(agent: Agent, saved: str, home: Path) -> tuple[str, list[str]]:
    plan = getattr(load_skill(agent.tool, "account.py"), "overseer_session", None)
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


def build_plan(
    request: LaunchRequest,
    settings: PersonalisationSettings,
    agent: Agent,
    home: Path,
    *,
    folder: Path,
    guardian: str,
    choice: GuardianChoice | None = None,
    session_id: str = "",
    conversation: Conversation | None = None,
) -> LaunchPlan:
    saved = conversation.thread if conversation else ""
    resume_plan = _session_plan(agent, saved, home) if session_id else None
    required_channels = [] if request.pairing is not None else request.channels
    channels = required_channels
    if not request.no_channel and request.pairing is None:
        channels = [*channels, *default_channels(settings, agent, guardian)]
    tool = get_tool(agent.tool)
    thread, arguments = resume_plan if resume_plan is not None else _session_plan(agent, "", home)
    new_conversation = bool(session_id) and not (saved and thread == saved and arguments)
    bindings: dict[str, str] = {}
    if channels and agent.provider is not None:
        raise OverseerError(f"account '{agent.id}' runs through Foundry: channels are not available on third-party providers")
    for channel_id in dict.fromkeys(channels):
        binding = owned_channel(settings, channel_id, guardian)
        if agent.tool not in _channel.channel_descriptor(binding.kind).tools:
            raise OverseerError(f"channel '{binding.id}' does not support tool '{agent.tool}'")
        bindings[binding.kind] = binding.id
    name_args = tool.overseer_name_args
    if name_args is not None and (not session_id or name_args.on_resume):
        name = f"{guardian} · {folder.name}" if guardian else folder.name
        arguments.extend(argument.replace("{name}", name) for argument in name_args.arguments)
    arguments.extend(request.arguments)
    return LaunchPlan(
        folder,
        agent.id,
        arguments,
        guardian,
        tool=agent.tool,
        profile=choice.profile if choice else None,
        identity=choice.identity if choice else None,
        session_id=session_id,
        conversation_id=conversation.id if conversation else "",
        thread=thread,
        new_conversation=new_conversation,
        channels=bindings,
        required_channels=required_channels,
        pairing=request.pairing,
    )


def prepare_launch(request: LaunchRequest, choice: GuardianChoice, stores: Stores, settings: PersonalisationSettings) -> LaunchPlan:
    GuardianLaunchChoice(stores.guardians).choose(choice)
    selected = select_account(request, settings, stores, choice.id)
    return build_plan(request, settings, selected, stores.home, folder=request.folder, guardian=choice.id, choice=choice)
