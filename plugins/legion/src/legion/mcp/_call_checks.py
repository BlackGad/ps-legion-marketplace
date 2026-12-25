# What every tool call passes: refusals, the input rules the schemas cannot say, the caller, and the reminder after it.
import json
import os
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import (
    CallToolRequest,
    CallToolResult,
    ServerResult,
    TextContent,
)

from legion.core._home import checked_home, legion_home
from legion.core._launch_record import (
    MEMBER,
    OPEN_CHAT_LIMITS,
    GuardianLaunch,
    is_member,
)
from legion.mcp._fastmcp import Forward, add_argument, replace_tool_calls
from legion.mcp._overseer_tool import open_chat_reminder, overseer_input_error
from legion.mcp._roadmap_tools import ROADMAP_WRITES
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.sessions._session import CALL_ID_PATTERN

_ACTION_ARGUMENTS: dict[str, dict[str, tuple[set[str], set[str]]]] = {  # Required and optional keys by tool and action.
    "dispatch": {
        "start": ({"request"}, set()),
        "progress": ({"id"}, set()),
        "collect": ({"id"}, {"abandon"}),
        "close": ({"id"}, set()),
    },
    "inbox": {
        "waiting": (set(), {"after", "limit"}),
        "taken": (set(), {"after", "limit"}),
        "others": (set(), {"after", "limit"}),
        "read": ({"letter_id"}, set()),
        "save": ({"letter_id", "part_id", "path"}, set()),
        "topics": (set(), {"repo", "page", "tag"}),
    },
    "inbox_write": {
        "send": (set(), {"guardian", "repo", "text", "files", "message_id"}),
        "answer": ({"letter_id"}, {"text", "files", "message_id"}),
        "tell_topics": ({"version"}, {"repo", "text_ids", "text", "files", "message_id"}),
        "take": ({"letter_id"}, set()),
        "done": ({"letter_id"}, {"note"}),
        "put_back": ({"letter_id", "taken_at"}, set()),
        "react": ({"letter_id", "emoji"}, set()),
    },
    "inbox_owner": {
        "list": (set(), set()),
        "finished": (set(), {"days", "guardian", "repo"}),
        "open": ({"letter_id"}, set()),
        "give": ({"letter_id", "revision", "guardian"}, set()),
        "put_back": ({"letter_id", "revision"}, set()),
        "delete": ({"letter_id", "revision"}, set()),
    },
    "channel_write": {
        "send": (set(), {"text", "format", "reply_to", "files"}),
        "react": ({"message", "emoji"}, set()),
    },
}


_CHAT_MAIL_TOOLS = {"channel", "channel_write"}


def _tool_call_error(request: CallToolRequest) -> str | None:
    if is_member(os.environ):
        return MEMBER
    tool = request.params.name
    arguments = request.params.arguments or {}
    if (session := arguments.get("session")) is not None and not isinstance(session, str):
        return "Input validation error: pass session as text."
    if isinstance(session, str) and CALL_ID_PATTERN.fullmatch(session) and session in json.dumps({key: value for key, value in arguments.items() if key != "session"}):
        return "Input validation error: Remove any call IDs from other fields. Pass the call ID only as session."
    if tool == "context" and (handoff := arguments.get("handoff_session")) is not None and not isinstance(handoff, str):
        return "Input validation error: pass the short session ID as handoff_session text."
    if tool == "overseer":
        return overseer_input_error(arguments)
    if tool not in _ACTION_ARGUMENTS:
        return None
    action = arguments.get("action", "waiting" if tool == "inbox" else None)
    if isinstance(action, str) and action in _ACTION_ARGUMENTS[tool]:
        # Check supplied keys before FastMCP fills defaults. The generated schema checks types and the action enum.
        # The shell passes its page budget with every action.
        required, optional = _ACTION_ARGUMENTS[tool][action]
        if missing := sorted(key for key in required if arguments.get(key) is None):
            return f"Input validation error: {tool} {action} requires {', '.join(missing)}"
        if unexpected := sorted(arguments.keys() - required - optional - {"action", "session", "max_tokens"}):
            fields = set().union(*(required | optional for required, optional in _ACTION_ARGUMENTS[tool].values()))
            names = ", ".join(key for key in unexpected if key in fields)
            return f"Input validation error: {tool} {action} does not accept {names or 'unknown arguments'}"
        if (tool, action) == ("channel_write", "send") and not (arguments.get("text") or arguments.get("files")):
            return "Input validation error: channel_write send needs text or files"
    return None


def check_tool_calls(server: FastMCP, home: Path | None) -> None:
    session_field = {"type": "string", "description": "The call ID from overseer. Required in an open chat for Guardian work."}
    add_argument(server, "session", session_field, skip="overseer")

    async def checked_call(request: CallToolRequest, forward: Forward) -> ServerResult:
        if error := _tool_call_error(request):
            return ServerResult(CallToolResult(isError=True, content=[TextContent(type="text", text=error)]))
        tool = request.params.name
        arguments = dict(request.params.arguments or {})
        session = arguments.pop("session", None) if tool != "overseer" else None

        ctx = ToolContext(server, lambda: legion_home(checked_home(home)))
        owner_home = None
        if tool != "overseer":
            try:
                stores = await finish_in_thread(lambda: ctx.stores)
                ctx.launch = await finish_in_thread(lambda: GuardianCaller(stores.sessions, os.environ).find(session))
                owner_home = stores.home
            except ValueError as error:
                if session:
                    return ServerResult(CallToolResult(isError=True, content=[TextContent(type="text", text=str(error))]))
                ctx.lookup_error = str(error)
        launch = ctx.launch
        if launch and launch.open_chat and tool in _CHAT_MAIL_TOOLS:
            result = ServerResult(CallToolResult(isError=True, content=[TextContent(type="text", text=OPEN_CHAT_LIMITS)]))
        elif tool in ROADMAP_WRITES:
            # Forward the whole payload so the strategy service can check every field together.
            if launch and launch.open_chat:
                arguments.setdefault("repo", str(launch.repo))
            result = await forward(request, {"arguments": arguments}, ctx, validate=False)
        else:
            result = await forward(request, arguments, ctx, validate=True)
        return await _finish_call(result, owner_home, launch, ctx.warnings)

    replace_tool_calls(server, checked_call)


async def _finish_call(result: ServerResult, owner_home: Path | None, launch: GuardianLaunch | None, warnings: list[str]) -> ServerResult:
    if isinstance(result.root, CallToolResult):
        if launch and owner_home is not None and (reason := await open_chat_reminder(owner_home, launch)):
            result.root.content.append(TextContent(type="text", text=reason))
            if result.root.structuredContent is not None:
                # Some tools show the model only the structured answer. The shell shows warnings.
                if not result.root.isError:
                    result.root.structuredContent["attention"] = reason
                warnings.append(reason)
        if warnings and not result.root.isError:
            meta = result.root.meta or {}
            result.root.meta = {**meta, "warnings": [*meta.get("warnings", []), *warnings]}
    return result
