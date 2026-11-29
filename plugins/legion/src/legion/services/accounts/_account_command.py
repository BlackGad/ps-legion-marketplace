# The command and environment shared by launches, explicit probes and inbox nudges.

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from legion.core._home import full_path, home_path
from legion.core._run import launch_environment
from legion.core._settings_models import Agent
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import command_prefix, target
from legion.services.foundry import recipe
from legion.services.foundry._az import AzAccessToken, check_token
from legion.services.foundry._types import ProviderFile


# A session or thread id as the tools print it, such as "session id: <uuid>" or {"session_id": "<uuid>"}.
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
SESSION_ID = re.compile(rf"(?:session|thread)[ _-]?id\W{{1,4}}({UUID})", re.IGNORECASE)


def reported_session_id(text: str) -> str | None:
    ids = SESSION_ID.findall(text)
    return ids[-1].lower() if ids else None


@dataclass(frozen=True)
class AccountCommand:
    program: Path
    prefix: list[str]
    set_env: dict[str, str]
    clear_env: list[str] = field(default_factory=list[str])
    provider_file: Optional[tuple[Path, ProviderFile]] = None
    notice: Optional[str] = None

    def words(self, arguments: Sequence[str]) -> list[str]:
        return [str(self.program), *self.prefix, *arguments]

    # The caller's environment (by default this process's, without legion's own virtual environment), changed for the account.
    def environment(self, base: Optional[Mapping[str, str]] = None) -> dict[str, str]:
        environment = dict(launch_environment() if base is None else base)
        for name in self.clear_env:
            environment.pop(name, None)
        return environment | self.set_env


# The account's own program, or the tool's stock one; the config folder variable comes from the tool, Foundry from its recipe.
def account_command(agent: Agent, home: Path, *, token_check: Callable[[], AzAccessToken] = check_token) -> AccountCommand:
    tool = get_tool(agent.tool)
    program, prefix = command_prefix(target(agent, tool, home))
    legion_home = {"LEGION_HOME": str(full_path(home))}
    if agent.provider is None:
        folder = full_path(home_path(agent.config_dir, home))
        return AccountCommand(program, prefix, {tool.config_env: str(folder), **legion_home})
    launch = recipe(agent).launch(agent, home, token_check())
    return AccountCommand(program, prefix, launch.set | legion_home, launch.clear, launch.provider_file, launch.notice)
