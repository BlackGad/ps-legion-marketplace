import _thread
import contextlib
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import Implementation, TextContent
from pydantic import JsonValue

from legion.reports._answer import Answer, failure
from legion.core import _stop_event
from legion.core._home import checked_home, legion_home
from legion.core._launch_record import MEMBER, is_member
from legion.mcp._artifacts_tool import add_artifacts_tool
from legion.mcp._bridge import MEMBER_BRIDGE_REFUSAL, JsonObject
from legion.mcp._call_checks import check_tool_calls
from legion.mcp._context_tools import add_context_tools
from legion.mcp._dispatch_tool import add_dispatch_tool
from legion.mcp._fastmcp import wraps_output
from legion.mcp._inbox_tools import add_inbox_tools
from legion.mcp._limits_tool import add_limits_tool
from legion.mcp._overseer_tool import add_overseer_tool
from legion.mcp._roadmap_tools import add_roadmap_tools
from legion.mcp._status_tool import add_status_tool
from legion.mcp._story_tool import add_story_tool


# How long the server gets to end on its own after the stop event, before the process is ended.
STOP_GRACE_SECONDS = 2.0


def build(home: Optional[Path] = None) -> FastMCP:
    server = FastMCP("legion", log_level="ERROR")

    # The order here is the order of the tool list.
    add_status_tool(server)
    add_overseer_tool(server)
    add_context_tools(server)
    add_limits_tool(server, home)
    add_dispatch_tool(server)
    add_inbox_tools(server)
    add_roadmap_tools(server, home)
    add_story_tool(server, home)
    add_artifacts_tool(server)

    check_tool_calls(server, home)
    return server


# The shell bridge: one call through an in-memory session with the same server, so validation, request context and time limits are MCP's.
# `arguments` builds the argument object from the tool's input schema; a ValueError from it is a usage problem.
async def call(home: Optional[Path], tool: str, arguments: Callable[[JsonObject], JsonObject], report: Optional[Callable[[str], None]] = None) -> Answer:
    if is_member(os.environ):
        return failure("refused", MEMBER_BRIDGE_REFUSAL)
    server = build(home)

    async def on_progress(progress: float, total: float | None, message: str | None) -> None:
        # The SDK fixes this signature; only the message is shown.
        del progress, total
        if report is not None and message is not None:
            report(message)

    async with create_connected_server_and_client_session(server, client_info=Implementation(name="legion-shell", version="1")) as session:
        listed = {item.name: item for item in (await session.list_tools()).tools}
        if tool not in listed:
            return failure("usage", f"unknown tool {tool!r}; run legion mcp --help")
        schema = listed[tool].inputSchema
        try:
            argument_object = arguments(schema)
        except ValueError as error:
            return failure("usage", str(error))
        if "max_tokens" in schema.get("properties", {}):
            argument_object.setdefault("max_tokens", 0)
        result = await session.call_tool(tool, argument_object, progress_callback=on_progress)
    text = "\n".join(part.text for part in result.content if isinstance(part, TextContent))
    if result.isError:
        text = text.removeprefix(f"Error executing tool {tool}: ")
        return failure("usage" if text.startswith("Input validation error") else "failed", text)
    data: JsonValue = result.structuredContent if result.structuredContent is not None else text
    # The SDK wraps unions, lists and strings as {"result": value}.
    if result.structuredContent is not None and wraps_output(server, tool):
        data = result.structuredContent["result"]
    warnings = (result.meta or {}).get("warnings", [])
    return Answer(ok=True, data=data, warnings=warnings)


# The stop event interrupts the server. A blocked read of stdin cannot be cancelled, so the process ends after a short grace.
def _stop_serving() -> None:
    _thread.interrupt_main()
    time.sleep(STOP_GRACE_SECONDS)
    os._exit(0)


# While it serves, this process is registered for the stop event; an update makes it exit.
def main(home: Optional[Path] = None) -> int:
    if is_member(os.environ):
        print(MEMBER, file=sys.stderr)
        return 1
    with _stop_event.registered(legion_home(checked_home(home)), _stop_serving), contextlib.suppress(KeyboardInterrupt):
        build(home).run(transport="stdio")
    return 0
