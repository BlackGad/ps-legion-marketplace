import os
import re
import time
from collections.abc import Callable
from pathlib import Path

from legion.core import _settings_io
from legion.core._launch_record import GuardianLaunch
from legion.core._run import run_command
from legion.core._skill_limits import tool_label
from legion.services.accounts._account_command import account_command
from legion.services.accounts._accounts import AccountError, get_tool
from legion.services.accounts._launchers import LauncherError
from legion.services.foundry._az import AzAccessToken, check_token

NUDGE_TIMEOUT_SECONDS = 15
# Characters that another cmd.exe pass, such as the one inside a .cmd program (an npm shim), could change in a quoted argument.
CMD_CHANGES = re.compile(r'[%!^"]')


# Return whether the wake succeeded.
def nudge(launch: GuardianLaunch, pointer: str, home: Path, warn: Callable[[str], None]) -> bool:
    if not launch.session_id or not launch.thread:
        return False
    try:
        template = get_tool(launch.tool).inbox_queue_args
    except (AccountError, OSError, ValueError):
        warn(f"message saved; {tool_label(launch.tool)} nudge failed.")
        return False
    if not template:
        return False
    if _queue_pointer(launch.account, launch.thread, pointer, home, template):
        return True
    warn(f"message saved; {tool_label(launch.tool)} nudge failed.")
    return False


def _queue_pointer(account: str, session: str, pointer: str, home: Path, template: list[str]) -> bool:
    values = {"{session}": session, "{pointer}": pointer}
    arguments = [values.get(arg, arg) for arg in template]
    # A .cmd program reads its arguments in a second cmd.exe pass on Windows, so text that pass could change is not sent.
    if os.name == "nt" and any(CMD_CHANGES.search(argument) for argument in arguments):
        return False
    # Preparing the account and queueing share one deadline; a Foundry account never starts an interactive az login here.
    deadline = time.monotonic() + NUDGE_TIMEOUT_SECONDS

    def token() -> AzAccessToken:
        remaining = min(NUDGE_TIMEOUT_SECONDS, deadline - time.monotonic())
        if remaining <= 0:
            raise ValueError("the nudge deadline has passed")
        return check_token(login=False, timeout=remaining)

    try:
        agent = next((item for item in _settings_io.load(home).agents if item.id == account), None)
        if agent is None:
            return False
        command = account_command(agent, home, token_check=token)
        remaining = min(NUDGE_TIMEOUT_SECONDS, deadline - time.monotonic())
        if remaining <= 0:
            return False
        words = command.words(arguments)
        result = run_command(words[0], words[1:], timeout=remaining, env=command.environment())
    except (AccountError, LauncherError, _settings_io.SettingsError, OSError, ValueError):
        return False
    return result.exit_code == 0
