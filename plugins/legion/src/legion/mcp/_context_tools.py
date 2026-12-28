from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from legion.mcp._context_view import read_context, read_session_handoff
from legion.mcp._fastmcp import close_tool_schemas, has_tool
from legion.mcp._paging import Page, PageBudget, PageNumber
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext, chat_folder
from legion.services.repository._repository import require_launch
from legion.services.status._remember import MemoryReceipt, MemoryScope, remember


def add_context_tools(server: FastMCP) -> None:
    @server.tool(
        description="Read the base context, use path to read the place context, or use handoff_session with a short ID to read its full handoff. Follow next and join the page text.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def context(ctx: ToolContext, path: str | None = None, page: PageNumber = 1, tag: str | None = None, max_tokens: PageBudget = None, handoff_session: str | None = None) -> str | Page:
        stores = ctx.stores
        launch = require_launch(ctx.caller)
        if handoff_session is not None and path is not None:
            raise ValueError("Read a place by path or a handoff by short session ID in separate calls.")
        if handoff_session is not None:
            return await read_session_handoff(stores.sessions, launch, handoff_session, page, tag, max_tokens)
        return await read_context(stores, launch, path, page, tag, max_tokens, story=has_tool(ctx.fastmcp, "story"))

    @server.tool(
        description="Save one durable owner choice or lesson. Requires current base context and, for repo or team notes, the current place context.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False),
    )
    async def context_write(
        ctx: ToolContext, action: Literal["add"], text: str, repo: str | None = None, scope: MemoryScope = "repo", override: bool = False
    ) -> Annotated[CallToolResult, MemoryReceipt]:
        del action  # The schema accepts only add.
        folder = Path(repo) if repo is not None else chat_folder(ctx.launch)
        stores = ctx.stores
        warnings: list[str] = []
        receipt = await finish_in_thread(lambda: remember(folder, stores, text, scope, ctx.caller, override=override, warn=warnings.append))
        return CallToolResult(
            content=[TextContent(type="text", text=receipt.model_dump_json())],
            structuredContent=receipt.model_dump(mode="json"),
            _meta={"warnings": warnings} if warnings else None,
        )

    close_tool_schemas(server, "context", "context_write")
