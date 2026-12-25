import json
from typing import Literal

from legion.core._plugin import tool_file
from legion.core._settings_models import PersonalisationSettings, ToolDescriptor


def tool_options(settings: PersonalisationSettings, tool: ToolDescriptor, role: Literal["overseer", "member"]) -> dict[str, str | bool]:
    section = tool.member if role == "member" else tool.overseer
    if section is None:
        return {}
    try:
        schema = json.loads(tool_file(tool.id, section.options).read_bytes())
    except (OSError, ValueError):
        return {}
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        return {}

    saved = (settings.tool_options or {}).get(role, {}).get(tool.id, {})
    options: dict[str, str | bool] = {}
    for name, field in properties.items():
        if not isinstance(field, dict):
            continue
        default = field.get("default")
        choice = saved.get(name, default)
        if field.get("type") == "boolean" and isinstance(default, bool):
            options[name] = choice if isinstance(choice, bool) else default
        elif field.get("type") == "string" and isinstance(default, str) and isinstance(allowed := field.get("enum"), list) and default in allowed:
            options[name] = choice if isinstance(choice, str) and choice in allowed else default
    return options
