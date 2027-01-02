from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from legion.core._strategy_models import TaskKey
from legion.mcp._progress import progress_sender
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext
from legion.services.dispatch import (
    CollectResult,
    Receipt,
    Request,
    close_dispatch,
    collect,
    link_dispatch,
    start,
)
from legion.services.dispatch import progress as dispatch_progress
from legion.services.dispatch._admit import DispatchId


def add_dispatch_tool(server: FastMCP) -> None:
    @server.tool(
        description=(
            "Start a detached member with request, including kind and task, and return its receipt. "
            "Repeat an interrupted start with the same inputs. For a start from before an update, use progress with its ID. "
            "Use link with id and task_key to link a dispatch to an open task in its project, even after the run ends. "
            "Use progress with id for the latest output, including skipped bytes. "
            "Use collect with id to recover a result. Set abandon only with the owner's approval. "
            "Use close with id to record closure and show account limits. Start, link, collect and close require a Guardian launch."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=True),
    )
    async def dispatch(
        ctx: ToolContext,
        action: Literal["start", "link", "progress", "collect", "close"],
        request: Request | None = None,
        id: DispatchId | None = None,
        task_key: TaskKey | None = None,
        abandon: bool = False,
    ) -> Receipt | CollectResult | str:
        stores = ctx.stores
        if action == "progress":
            assert id is not None  # Required by action validation.
            return await finish_in_thread(lambda: dispatch_progress(stores.home, id))

        progress = progress_sender(ctx)
        if action == "start":
            assert request is not None
            return await finish_in_thread(lambda: start(stores, request, ctx.caller, copy_progress=progress))

        assert id is not None
        if action == "link":
            assert task_key is not None
            return await finish_in_thread(lambda: link_dispatch(stores, id, task_key, ctx.caller))
        if action == "collect":

            def settle() -> CollectResult:
                if progress is not None:
                    progress(f"Collecting dispatch {id}...")
                return collect(stores, id, ctx.caller, abandon=abandon, warn=ctx.warnings.append)

            return await finish_in_thread(settle)
        return await finish_in_thread(lambda: close_dispatch(stores, id, ctx.caller, progress=progress, warn=ctx.warnings.append))
