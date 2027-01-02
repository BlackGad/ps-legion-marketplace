# The command and environment shared by launches, explicit probes and wakes.

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from legion.core._home import (
    full_path,
    home_path,
    link_refusal,
    owner_path_safe,
)
from legion.core._run import launch_environment, tool_environment
from legion.core._settings_models import Agent, ToolDescriptor
from legion.services.accounts._accounts import get_tool
from legion.services.accounts._launchers import LauncherError, command_prefix, target
from legion.services.foundry import ProviderFile, launch
from legion.services.foundry._az import AzAccessToken, check_token


def _empty_directory(folder: Path, home: Path, *, mode: int = 0o777) -> None:
    if not owner_path_safe(folder, home):
        raise LauncherError(link_refusal(folder))
    try:
        folder.mkdir(mode=mode, parents=True, exist_ok=True)
    except FileExistsError:
        raise LauncherError(f"{folder} must be empty; move its files out by hand") from None
    if next(folder.iterdir(), None) is not None:
        raise LauncherError(f"{folder} must be empty; move its files out by hand")


@dataclass(frozen=True)
class AccountCommand:
    program: Path
    prefix: list[str]
    set_env: dict[str, str]
    tool: ToolDescriptor
    clear_env: list[str] = field(default_factory=list[str])
    provider_file: ProviderFile | None = None
    notice: Optional[str] = None
    home: Path | None = None

    def words(self, arguments: Sequence[str]) -> list[str]:
        return [str(self.program), *self.prefix, *arguments]

    # The caller's environment (by default this process's, without legion's own virtual environment), changed for the account.
    def environment(self, base: Optional[Mapping[str, str]] = None, *, probe: Path | None = None) -> dict[str, str]:
        tool = self.tool
        inherited = launch_environment() if base is None else base
        if probe is not None:
            environment = tool_environment({**inherited, **self.set_env}, tool, clear=self.clear_env, probe=probe, account_probe=True)
            if tool.config_env:
                environment[tool.config_env] = self.set_env[tool.config_env]
            return environment
        scratch = None
        if (policy := tool.identity_environment) is not None and policy.directory:
            assert self.home is not None
            scratch = self.home / ".legion" / "temp" / policy.directory
            _empty_directory(scratch, self.home, mode=0o700)
        return tool_environment(inherited, tool, clear=self.clear_env, empty_config=scratch) | self.set_env


# The account's own program, or the tool's stock one, with the tool's profile and any Foundry settings.
def account_command(agent: Agent, home: Path, *, token_check: Callable[[], AzAccessToken] = check_token) -> AccountCommand:
    tool = get_tool(agent.tool)
    program, prefix = command_prefix(target(agent, tool, home))
    environment = {"LEGION_HOME": str(full_path(home))}
    if agent.provider is None:
        folder = str(full_path(home_path(agent.config_dir, home)))
        return AccountCommand(program, [*prefix, *tool.profile_arguments(folder)], tool.profile_environment(folder) | environment, tool, home=home)
    variables, removed, file, notice = launch(agent, home, tool, token_check)
    return AccountCommand(program, prefix, variables | environment, tool, removed, file, notice, home)
