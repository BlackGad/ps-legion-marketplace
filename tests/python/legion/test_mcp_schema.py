import json
from pathlib import Path

import anyio
from mcp.shared.memory import create_connected_server_and_client_session

from legion.mcp.server import build


def test_dispatch_lists_optional_attachments(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            dispatch = next(tool for tool in (await session.list_tools()).tools if tool.name == "dispatch")
            schema = dispatch.inputSchema
            print(json.dumps(schema, indent=2, sort_keys=True))
            attachments = schema["properties"]["attachments"]
            assert attachments["type"] == "array"
            assert attachments["items"]["type"] == "string"
            assert attachments["default"] == []
            assert "attachments" not in schema["required"]

    anyio.run(check)


def test_takeover_brief_advertises_when_to_take_the_lease(tmp_path: Path) -> None:
    async def check() -> None:
        async with create_connected_server_and_client_session(build(tmp_path)) as session:
            brief = next(tool for tool in (await session.list_tools()).tools if tool.name == "takeover_brief")
            assert brief.description is not None
            assert "legion lease take" in brief.description
            assert "every takeover" in brief.description
            assert "after context compaction" in brief.description

    anyio.run(check)
