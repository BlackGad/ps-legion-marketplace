# Explicit limits probes by tool. Foundry accounts check their Azure token.
from collections.abc import Callable
from pathlib import Path

from legion.core._home import home_path
from legion.core._settings_models import Agent
from legion.services.accounts._account_command import AccountCommand, account_command
from legion.services.limits._models import LimitRow

from legion.services.limits.limit_probes import (
    claude,
    codex,
    copilot,
    foundry,
)
from legion.services.limits.limit_probes._ping import first_line

__all__ = ["LimitRow", "LimitsError", "account_rows"]

Reader = Callable[[AccountCommand, Path, float], list[LimitRow]]
READERS: dict[str, Reader] = {"claude": claude.read, "codex": codex.read, "copilot": copilot.read}
DEFAULT_TIMEOUT = 120


class LimitsError(Exception):
    pass


# The rows of one account; an unexpected failure becomes an 'error:' row instead of stopping the table.
def account_rows(agent: Agent, home: Path, timeout: float) -> list[LimitRow]:
    try:
        if agent.provider and agent.provider.kind == "foundry":
            check = foundry.check_token(timeout)
            return [LimitRow(used="-", resets="-", status="token ok" if check.ok else first_line(check.error))]
        reader = READERS.get(agent.tool)
        if reader is None:
            return [LimitRow(status=f"no limits reader for {agent.tool}")]
        return reader(account_command(agent, home), home_path(agent.config_dir, home), timeout)
    except Exception as error:
        return [LimitRow(status="error: " + first_line(str(error)))]
