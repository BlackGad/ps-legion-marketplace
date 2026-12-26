import json
from dataclasses import dataclass
from typing import Literal

from legion.core._plugin import tool_file
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor


@dataclass(frozen=True)
class ToolOption:
    name: str
    title: str
    help: str
    choices: list[str]  # Empty for a switch.
    default: str | bool
    value: str | bool  # What the next start gets.
    lost: bool  # The saved choice is no longer allowed.


def read_tool_options(settings: PersonalisationSettings, tool: ToolDescriptor, role: Literal["overseer", "member"]) -> list[ToolOption]:
    section = tool.member if role == "member" else tool.overseer
    if section is None:
        return []
    try:
        schema = json.loads(tool_file(tool.id, section.options).read_bytes())
    except (OSError, ValueError):
        return []
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return []

    saved = (settings.tool_options or {}).get(role, {}).get(tool.id, {})
    options = []
    for name, field in properties.items():
        if not isinstance(field, dict):
            continue
        default = field.get("default")
        choice = saved.get(name, default)
        if field.get("type") == "boolean" and isinstance(default, bool):
            choices, known = [], isinstance(choice, bool)
        elif field.get("type") == "string" and isinstance(default, str) and isinstance(choices := field.get("enum"), list) and default in choices:
            known = isinstance(choice, str) and choice in choices
        else:
            continue
        value = choice if known and isinstance(choice, str | bool) else default
        options.append(ToolOption(name, str(field.get("title", name)), str(field.get("description", "")), choices, default, value, not known))
    return options


def tool_options(settings: PersonalisationSettings, tool: ToolDescriptor, role: Literal["overseer", "member"]) -> dict[str, str | bool]:
    return {option.name: option.value for option in read_tool_options(settings, tool, role)}
