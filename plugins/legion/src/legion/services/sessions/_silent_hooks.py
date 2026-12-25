import time
from pathlib import Path

from legion.core._launch_record import (
    GuardianLaunch,
    launch_path,
    read_guardian_launch,
    tool_hooks,
)

# A tool needs a moment to run its start hook after Legion wrote the launch.
START_SECONDS = 10


class SilentHooks:
    # Finds a launch whose start hook never reported: the tool did not run Legion's hooks.

    def __init__(self, home: Path) -> None:
        self.home = home

    def warning(self, launch: GuardianLaunch) -> str | None:
        # An open chat has no start hook.
        if launch.open_chat:
            return None
        current = read_guardian_launch(self.home, launch.launch_id)
        if current is None or current.hook_reported:
            return None
        hooks = tool_hooks(current.tool)
        if not hooks.get("threadEvidence"):
            return None
        try:
            started = launch_path(self.home, current.launch_id).stat().st_mtime
        except OSError:
            return None
        if time.time() - started < START_SECONDS:
            return None
        approve = hooks.get("approve") or "in the tool"
        return f"Tell the owner: Legion's hooks did not run, so letters cannot wake this session; approve them {approve} and start the session again."
