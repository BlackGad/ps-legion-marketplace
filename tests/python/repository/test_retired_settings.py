import json
from collections.abc import Iterator
from typing import Any

from conftest import REPO
from legion.core._validate import RETIRED_SETTINGS

SHIPPED_SETTINGS = {
    "$schema",
    "agents",
    "agents[].command",
    "agents[].configDir",
    "agents[].id",
    "agents[].provider",
    "agents[].provider.default",
    "agents[].provider.deployments",
    "agents[].provider.deployments[].alias",
    "agents[].provider.deployments[].model",
    "agents[].provider.deployments[].name",
    "agents[].provider.endpoint",
    "agents[].provider.kind",
    "agents[].tool",
    "agents[].worker",
    "channels",
    "dashboard_address",
    "finished_letter_days",
    "guardian_story",
    "knowledgeEnabled",
    "member_mode",
    "redoc",
    "reread_hours",
    "schemaVersion",
    "service_port",
    "swagger",
    "tool_options",
    "tool_options.member",
    "tool_options.overseer",
    "workers",
    "workers[].id",
    "workers[].identity",
    "workers[].os",
    "workers[].version",
}


def paths(schema: dict[str, Any], definitions: dict[str, Any], prefix: str = "") -> Iterator[str]:
    if reference := schema.get("$ref"):
        schema = definitions[reference.removeprefix("#/$defs/")]
    properties = schema.get("properties", {})
    if names := schema.get("propertyNames", {}).get("enum"):
        properties = properties | dict.fromkeys(names, schema.get("additionalProperties", {}))
    for name, child in properties.items():
        path = f"{prefix}.{name}" if prefix else name
        yield path
        yield from paths(child, definitions, path)
    if items := schema.get("items"):
        yield from paths(items, definitions, prefix + "[]")


def test_every_shipped_personal_setting_is_live_or_retired() -> None:
    schema = json.loads((REPO / "plugins/legion/schemas/personalisation.schema.json").read_bytes())
    live = set(paths(schema, schema["$defs"]))
    retired = set(RETIRED_SETTINGS)
    assert all(path and not any(character in path for character in ".[]") for path in retired), "Only root settings can be retired"
    assert live.isdisjoint(retired)
    assert live | retired == SHIPPED_SETTINGS
