import json
from dataclasses import dataclass
from typing import Literal

from legion.core._member_mode import MODE_OPTION
from legion.core._plugin import tool_file
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor


@dataclass(frozen=True)
class ToolOption:
    name: str
    title: str
    help: str
    switch: bool
    choices: list[str]  # Empty for a switch.
    default: str | bool
    value: str | bool  # What the next start gets.
    lost: bool  # The saved choice is no longer allowed.


def read_tool_options(settings: PersonalisationSettings, tool: ToolDescriptor, role: Literal["overseer", "member"], *, local: bool = True) -> list[ToolOption] | None:
    section = tool.member if role == "member" else tool.overseer
    if section is None:
        return None
    try:
        schema = json.loads(tool_file(tool.id, section.options).read_bytes())
    except (OSError, ValueError):
        return []
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return []

    saved = (settings.tool_options or {}).get(role, {}).get(tool.id, {})
    options = []
    try:
        for name, field in properties.items():
            default = field["default"]
            switch = field["type"] == "boolean"
            choices = [] if switch else field["enum"]
            choice = saved.get(name, default)
            known = isinstance(choice, bool) if switch else isinstance(choice, str) and choice in choices
            value = choice if known and isinstance(choice, str | bool) else default
            if local and role == "member" and name == MODE_OPTION and settings.member_mode is not None:
                value, known = settings.member_mode, True
            options.append(ToolOption(name, field["title"], field.get("description", ""), switch, choices, default, value, not known))
    except (KeyError, TypeError):
        return []
    return options


def tool_options(settings: PersonalisationSettings, tool: ToolDescriptor, role: Literal["overseer", "member"], *, local: bool = True) -> dict[str, str | bool]:
    return {option.name: option.value for option in read_tool_options(settings, tool, role, local=local) or []}
