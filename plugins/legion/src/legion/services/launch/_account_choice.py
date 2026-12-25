from legion.core import _home
from legion.core._output import no_accounts
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.services.accounts._accounts import require_agent
from legion.services.accounts._overseer_eligibility import can_lead, require_overseer
from legion.services.channels import _channel
from legion.services.channels._launch_channels import owned_channel
from legion.services.channels._pairing import check_pairing_rows, pairing_agents
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch._request import LaunchRequest
from legion.services.stores import Stores


def _select(settings: PersonalisationSettings, account: str | None, tool: str | None, channels: list[str], guardian: str) -> Agent:
    if account:
        selected = require_agent(settings, account, tool)
        if tool and selected.tool != tool:
            raise OverseerError(f"account '{account}' is a {selected.tool} account, not {tool}")
        require_overseer(selected.tool)
        return selected
    if tool:
        require_overseer(tool)
    eligible = [agent for agent in settings.agents if can_lead(settings, agent) and (not tool or agent.tool == tool)]
    for channel_id in channels:
        channel = owned_channel(settings, channel_id, guardian)
        supported = _channel.channel_descriptor(channel.kind).tools
        if tool and tool not in supported:
            raise OverseerError(f"channel '{channel.id}' does not support tool '{tool}'")
        eligible = [agent for agent in eligible if agent.tool in supported and agent.provider is None]
    if not settings.agents:
        raise OverseerError(no_accounts("legion"), accounts=[])
    if not eligible:
        raise OverseerError("no account fits. Run legion account list to see your accounts or use legion account add <tool> to add a suitable local account.", accounts=[])
    if len(eligible) == 1:
        return eligible[0]
    raise OverseerError("Choose an account with legion --guardian <id> --account <id>", accounts=eligible)


def select_account(request: LaunchRequest, settings: PersonalisationSettings, stores: Stores, guardian: str) -> Agent:
    if pairing := request.pairing:
        check_pairing_rows(settings, pairing, guardian)
        required = _channel.channel_descriptor(pairing.kind).pairing_tool
        eligible = settings.model_copy(update={"agents": pairing_agents(settings, required)})
        return _select(eligible, request.account, required, [], guardian)
    try:
        return _select(settings, request.account, request.tool, request.channels, guardian)
    except OverseerError as error:
        if error.accounts:
            eligible = {(agent.id, agent.tool) for agent in error.accounts}
            previous = (
                conversation
                for session in stores.sessions.list_sessions(lambda _warning: None)
                if session.guardian == guardian
                for conversation in session.conversations
                if (conversation.account, conversation.tool) in eligible and _home.same_path(conversation.folder, request.folder)
            )
            if last := max(previous, key=lambda item: item.last_activity, default=None):
                error.last = last.account
        raise
