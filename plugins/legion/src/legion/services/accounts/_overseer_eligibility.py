from legion.core._settings_models import Agent, PersonalisationSettings, resolve_worker
from legion.services.accounts._accounts import get_tool
from legion.services.guardians._overseer_error import OverseerError


def can_lead(settings: PersonalisationSettings, agent: Agent) -> bool:
    return get_tool(agent.tool).can_lead(resolve_worker(settings, agent.worker).kind)


def continuation_accounts(settings: PersonalisationSettings, account: str, tool: str) -> list[Agent]:
    return [agent for agent in settings.agents if (agent.id != account or agent.tool != tool) and can_lead(settings, agent)]


def require_overseer(tool: str) -> None:
    if not get_tool(tool).can_lead("local"):
        raise OverseerError(f"Tool {tool} cannot oversee this repository. Choose an overseer account.")
