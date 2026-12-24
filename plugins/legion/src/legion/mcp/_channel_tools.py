import time
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel

from legion.core._home import checked_home, legion_home
from legion.mcp._fastmcp import close_tool_schemas
from legion.mcp._paging import PageBudget
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext
from legion.services.channels import _channel, _queue, _telegram
from legion.services.channels._telegram import OutgoingFile


# Leave 5 s for serialization within Copilot's documented 30 s default.
CALL_BUDGET = 25.0


class Sent(BaseModel):
    ids: list[str]


def add_channel_tools(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="Read this launch's channel receiver state and unread owner messages. Marks the returned batch read. Read again while more is true.",
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def channel(ctx: ToolContext, max_tokens: PageBudget = None) -> _queue.ChannelBatch:
        channel_home = legion_home(checked_home(home))
        return await finish_in_thread(lambda: _queue.read_batch(channel_home, max_tokens, ctx.warnings.append, ctx.caller))

    @server.tool(
        description=(
            "Send a message or files to the owner through this launch's channel, or react to one of the owner's messages. "
            "The channel is the one this Guardian launch owns; no chat or channel is named. "
            "text longer than the kind's limit is split. format is text (default) or markdown, in the kind's own markup. "
            "reply_to and message are message IDs from the channel. Each file needs an absolute path and may say how to send it with as. Returns the sent message IDs. "
            "Requires a Guardian launch with a channel."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
    )
    async def channel_write(
        ctx: ToolContext,
        action: Literal["send", "react"],
        text: str | None = None,
        format: Literal["text", "markdown"] | None = None,
        reply_to: str | None = None,
        files: list[OutgoingFile] | None = None,
        message: str | None = None,
        emoji: str | None = None,
    ) -> Sent:
        channel_home = legion_home(checked_home(home))
        deadline = time.monotonic() + CALL_BUDGET

        def write() -> Sent:
            row = _channel.owned_channel(channel_home, "channel_write", ctx.caller)
            if action == "send":
                return Sent(ids=_telegram.send(row.id, row.target, text, format, reply_to, files or [], home=channel_home, deadline=deadline))
            assert message is not None  # Required by action validation.
            assert emoji is not None
            _telegram.react(row.id, row.target, message, emoji, home=channel_home, deadline=deadline)
            return Sent(ids=[])

        return await finish_in_thread(write)

    close_tool_schemas(server, "channel")
