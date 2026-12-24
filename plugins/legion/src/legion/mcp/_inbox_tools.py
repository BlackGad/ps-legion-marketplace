from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from legion.core._home import checked_home, legion_home
from legion.mcp._fastmcp import close_tool_schemas
from legion.mcp._paging import PageBudget
from legion.mcp._progress import progress_sender
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext
from legion.services.channels import _inbox


def add_inbox_tools(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="Read this Guardian's unread messages and mark the returned batch read. Read again while more is true.",
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def inbox(ctx: ToolContext, max_tokens: PageBudget = None) -> _inbox.InboxBatch:
        selected_home = legion_home(checked_home(home))
        return await finish_in_thread(lambda: _inbox.read_batch(selected_home, max_tokens, ctx.warnings.append, ctx.caller))

    @server.tool(
        description="Send a message as this Guardian to the Guardian named by guardian.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
    )
    async def inbox_write(
        ctx: ToolContext,
        action: Literal["send"],
        text: Annotated[str, Field(min_length=1)],
        guardian: str,
    ) -> _inbox.InboxReceipt:
        del action
        stores = ctx.stores
        progress = progress_sender(ctx)
        return await finish_in_thread(lambda: _inbox.send_to_guardian(stores, text, guardian, ctx.warnings.append, progress, ctx.caller))

    close_tool_schemas(server, "inbox", "inbox_write")
