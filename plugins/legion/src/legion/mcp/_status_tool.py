from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from legion.core._place import find_place
from legion.host._host_client import read_service
from legion.mcp._paging import (
    Page,
    PageBudget,
    PageNumber,
    folder_key_of,
    paged,
)
from legion.mcp._progress import progress_sender
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext, chat_folder, page_launch
from legion.services.repository._repository import require_launch
from legion.services.status import status as read_status
from legion.services.status._models import StatusReport
from legion.services.takeover.brief import TakeoverBrief
from legion.services.takeover.brief import takeover_brief as read_takeover_brief


def add_status_tool(server: FastMCP) -> None:
    @server.tool(
        description=(
            "The overview reads Legion health, accounts, channels, the container engine, workers and issues with fixes. "
            "Read the takeover view for context and account limits once per takeover and after context compaction, "
            "after reading all of `context`. The takeover view requires a Guardian launch. "
            "Use full=true for the full run and strategy lists in the takeover view. For a paged report, follow next until empty and join the page text."
        ),
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True),
    )
    async def status(
        ctx: ToolContext,
        view: Literal["overview", "takeover"] = "overview",
        repo: str | None = None,
        page: PageNumber = 1,
        full: bool = False,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> StatusReport | TakeoverBrief | Page:
        folder = Path(repo) if repo is not None else chat_folder(ctx.launch)
        stores = ctx.stores
        launch_id = page_launch(ctx.launch)
        if view == "takeover":
            place = await finish_in_thread(lambda: find_place(folder, stores.home))
            launch_id = require_launch(ctx.caller, place.main).launch_id
        folder_key = await folder_key_of(folder) if view == "takeover" else ""

        progress = progress_sender(ctx, limit_check=True)

        async def produce() -> StatusReport | TakeoverBrief:
            if view == "overview":
                return await finish_in_thread(lambda: read_status(stores, read_service))
            return await finish_in_thread(lambda: read_takeover_brief(folder, stores.sessions, ctx.caller, progress=progress, full=full))

        return await paged("status", produce, home=stores.home, scope=[view, folder_key, launch_id, full], page=page, tag=tag, max_tokens=max_tokens)
