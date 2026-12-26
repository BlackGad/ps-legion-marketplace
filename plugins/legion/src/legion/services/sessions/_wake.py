import os
import re
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field

from legion.core import _settings_io
from legion.core._home import full_path, home_path
from legion.core._launch_record import GuardianLaunch
from legion.core._role_script import run_role_script
from legion.core._run import run_command
from legion.core._settings_models import Agent
from legion.core._skill_limits import tool_label
from legion.services.accounts._account_command import account_command
from legion.services.accounts._accounts import AccountError, get_tool, require_agent
from legion.services.accounts._launchers import LauncherError
from legion.services.foundry._az import check_token

WAKE_TIMEOUT_SECONDS = 15
# Characters that another cmd.exe pass, such as the one inside a .cmd program (an npm shim), could change in a quoted argument.
CMD_CHANGES = re.compile(r'[%!^"]')


class WakeReply(BaseModel, extra="forbid", strict=True):
    woken: bool = False
    args: list[str] = Field(default_factory=list)


def wake(launch: GuardianLaunch, message: str, home: Path, warn: Callable[[str], None]) -> bool:
    if not launch.session_id or not launch.thread or launch.pairing is not None or launch.open_chat:
        return False
    try:
        tool = get_tool(launch.tool)
        role = tool.overseer
        if role is None or "wake" not in role.capabilities:
            return False
        agent = require_agent(_settings_io.load(home), launch.account, launch.tool)
        reply = run_role_script(
            tool.id,
            role.script,
            home,
            {"call": "wake", "profile": str(full_path(home_path(agent.config_dir, home))), "launch": launch.launch_id, "thread": launch.thread, "message": message},
            WakeReply,
        )
        if reply.woken or (reply.args and _run_wake_command(agent, home, reply.args)):
            return True
    except (AccountError, LauncherError, _settings_io.SettingsError, OSError, ValueError):
        pass
    warn(f"message saved; {tool_label(launch.tool)} wake failed.")
    return False


def _run_wake_command(agent: Agent, home: Path, arguments: list[str]) -> bool:
    if os.name == "nt" and any(CMD_CHANGES.search(argument) for argument in arguments):
        return False
    command = account_command(agent, home, token_check=lambda: check_token(login=False, timeout=WAKE_TIMEOUT_SECONDS))
    words = command.words(arguments)
    return run_command(words[0], words[1:], timeout=WAKE_TIMEOUT_SECONDS, env=command.environment()).exit_code == 0
