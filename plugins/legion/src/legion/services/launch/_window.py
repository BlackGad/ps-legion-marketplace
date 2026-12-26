from pathlib import Path

from pydantic import BaseModel

from legion.core import _home
from legion.core._role_script import run_role_script
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.core._tool_options import tool_options
from legion.services.accounts._accounts import get_tool
from legion.services.launch._plan import LaunchPlan


class WindowPlan(BaseModel, extra="forbid", strict=True):
    args: list[str]
    thread: str | None


def window_plan(launch: LaunchPlan, agent: Agent, settings: PersonalisationSettings, home: Path) -> WindowPlan:
    tool = get_tool(agent.tool)
    assert tool.overseer is not None
    return run_role_script(
        tool.id,
        tool.overseer.script,
        launch.folder,
        {
            "call": "start",
            "profile": str(_home.home_path(agent.config_dir, home)),
            "thread": launch.thread or None,
            "name": f"{launch.guardian} · {launch.folder.name}" if launch.guardian else launch.folder.name,
            "arguments": launch.arguments,
            "prompt": "start overseer",
            "options": tool_options(settings, tool, "overseer"),
        },
        WindowPlan,
    )
