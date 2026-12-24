# Account eligibility and overseer sessions.
# Hand-built, reason: Legion's launch/resume policy is application behavior; no library supplies it.


from legion.core._settings_models import (
    Agent,
    PersonalisationSettings,
    resolve_worker,
)
from legion.services.accounts._accounts import get_tool
from legion.services.guardians._overseer_error import OverseerError


def _can_oversee(tool: str) -> bool:
    return get_tool(tool).can_lead("local")


def can_lead(settings: PersonalisationSettings, agent: Agent) -> bool:
    return get_tool(agent.tool).can_lead(resolve_worker(settings, agent.worker).kind)


def require_overseer(tool: str) -> None:
    if not _can_oversee(tool):
        raise OverseerError(f"Tool {tool} cannot oversee this repository. Choose an overseer account.")
