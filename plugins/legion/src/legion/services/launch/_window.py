from pathlib import Path

from pydantic import BaseModel

from legion.core import _home
from legion.core._role_script import run_role_script
from legion.core._settings_models import Agent, PersonalisationSettings
from legion.core._tool_options import tool_options
from legion.services.accounts._accounts import get_tool
from legion.services.channels import _channel
from legion.services.launch._plan import LaunchPlan


class WindowPlan(BaseModel, extra="forbid", strict=True):
    args: list[str]
    thread: str | None


def window_plan(launch: LaunchPlan, agent: Agent, settings: PersonalisationSettings, home: Path, channels: dict[str, str]) -> WindowPlan:
    kinds = [launch.pairing.kind] if launch.pairing is not None else channels
    integrations = [_channel.channel_descriptor(kind).tools[agent.tool] for kind in kinds]
    attach = [arg for ref in integrations for arg in ref.attach]
    separator = next((ref.prompt_separator for ref in integrations if ref.prompt_separator), None)
    prompt = "finish channel pairing" if launch.pairing is not None else "start overseer"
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
            "channel": {"arguments": attach, "separator": separator},
            "prompt": prompt,
            "options": tool_options(settings, tool, "overseer"),
        },
        WindowPlan,
    )
