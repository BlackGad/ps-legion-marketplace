# Everything that reaches into the private parts of FastMCP, so an update of the SDK breaks one file.
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import jsonschema
from mcp.server.fastmcp import FastMCP
from mcp.types import (
    CallToolRequest,
    CallToolResult,
    ServerResult,
    TextContent,
)

from legion.mcp._bridge import JsonObject
from legion.mcp._tool_context import ToolContext


class Forward(Protocol):
    # Runs the request's tool with these arguments, with or without the SDK's schema check.
    def __call__(self, request: CallToolRequest, arguments: JsonObject, context: ToolContext, *, validate: bool) -> Awaitable[ServerResult]: ...


class _CallArguments(JsonObject):
    # The SDK passes the argument mapping through validation to its callback.
    def __init__(self, arguments: JsonObject, context: ToolContext) -> None:
        super().__init__(arguments)
        self.context = context

    def __bool__(self) -> bool:
        # Keep the context even when the SDK receives a call with no arguments.
        return True


def close_tool_schemas(server: FastMCP, *names: str) -> None:
    for name in names:
        registered = server._tool_manager.get_tool(name)
        assert registered is not None
        registered.parameters["additionalProperties"] = False


def has_tool(server: FastMCP, name: str) -> bool:
    return server._tool_manager.get_tool(name) is not None


def set_tool_schema(server: FastMCP, name: str, schema: JsonObject) -> None:
    registered = server._tool_manager.get_tool(name)
    assert registered is not None
    registered.parameters = schema


def add_argument(server: FastMCP, name: str, schema: JsonObject, *, skip: str) -> None:
    for tool in server._tool_manager.list_tools():
        if tool.name != skip:
            tool.parameters["properties"][name] = dict(schema)


def wraps_output(server: FastMCP, name: str) -> bool:
    registered = server._tool_manager.get_tool(name)
    return registered is not None and registered.fn_metadata.wrap_output


def replace_tool_calls(server: FastMCP, handle: Callable[[CallToolRequest, Forward], Awaitable[ServerResult]]) -> None:
    # FastMCP permits coercion (including JSON strings into arrays) without input validation.
    protocol = server._mcp_server

    async def run_tool(name: str, arguments: JsonObject) -> Any:
        assert isinstance(arguments, _CallArguments)
        return await server._tool_manager.call_tool(name, arguments, context=arguments.context, convert_result=True)

    protocol.call_tool(validate_input=False)(run_tool)
    unchecked_call = protocol.request_handlers[CallToolRequest]
    protocol.call_tool(validate_input=True)(run_tool)
    validated_call = protocol.request_handlers[CallToolRequest]

    async def forward(request: CallToolRequest, arguments: JsonObject, context: ToolContext, *, validate: bool) -> ServerResult:
        params = request.params.model_copy(update={"arguments": _CallArguments(arguments, context)})
        if validate and request.params.name in {"inbox", "inbox_write", "inbox_owner"}:
            tool = server._tool_manager.get_tool(request.params.name)
            assert tool is not None
            try:
                jsonschema.validate(arguments, tool.parameters)
            except jsonschema.ValidationError as error:
                field = ".".join(map(str, error.path)) or "arguments"
                return ServerResult(CallToolResult(isError=True, content=[TextContent(type="text", text=f"Input validation error: check {field}.")]))
            validate = False
        send = validated_call if validate else unchecked_call
        return await send(request.model_copy(update={"params": params}))

    async def handled(request: CallToolRequest) -> ServerResult:
        return await handle(request, forward)

    protocol.request_handlers[CallToolRequest] = handled
