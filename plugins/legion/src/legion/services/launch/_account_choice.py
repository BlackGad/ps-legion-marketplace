# Account eligibility and overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.

from typing import Optional


from legion.core._output import NO_ACCOUNTS
from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
)
from legion.services.channels import (
    _channel,
)
from legion.services.guardians._overseer_error import OverseerError

from legion.services.accounts._overseer_eligibility import can_lead, require_overseer
from legion.services.channels._launch_channels import owned_channel

LAUNCH_OPTIONS = "legion --guardian <id> --account <id>"


def continuation_accounts(settings: PersonalisationSettings, account: str, tool: str) -> list[Agent]:
    return [agent for agent in settings.agents if (agent.id != account or agent.tool != tool) and can_lead(settings, agent)]


def select_account(settings: PersonalisationSettings, account: Optional[str], tool: Optional[str], channels: tuple[str, ...], guardian: str) -> Agent:
    if account:
        selected = _channel.require_agent(settings, account)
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
        raise OverseerError(NO_ACCOUNTS, accounts=[])
    if not eligible:
        raise OverseerError("no account fits. Run legion account list to see your accounts or use legion account add <tool> to add a suitable local account.", accounts=[])
    if len(eligible) == 1:
        return eligible[0]
    raise OverseerError(f"Choose an account with {LAUNCH_OPTIONS}", accounts=eligible)
