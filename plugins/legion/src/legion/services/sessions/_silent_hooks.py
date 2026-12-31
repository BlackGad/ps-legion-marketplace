import time
from pathlib import Path

from legion.core._launch_record import GuardianLaunch, launch_path, read_guardian_launch
from legion.services.accounts._accounts import get_tool

# A tool needs a moment to run its start hook after Legion wrote the launch.
START_SECONDS = 10


def silent_hook_warning(home: Path, launch: GuardianLaunch) -> str | None:
    # A sentence for a launch whose start hook has not reported its conversation.
    # An open chat has no start hook.
    if launch.open_chat:
        return None
    current = read_guardian_launch(home, launch.launch_id)
    if current is None or current.hook_reported:
        return None
    tool = get_tool(current.tool)
    if not tool.hooks.thread_evidence:
        return None
    try:
        started = launch_path(home, current.launch_id).stat().st_mtime
    except OSError:
        return None
    if time.time() - started < START_SECONDS:
        return None
    warning = "Tell the owner: Legion's start hook has not checked in"
    warning += ", so letters may not wake this session." if tool.overseer and "wake" in tool.overseer.capabilities else "."
    if tool.hooks.approve:
        warning += f" Approve Legion's hooks {tool.hooks.approve} and start the session again."
    return warning
