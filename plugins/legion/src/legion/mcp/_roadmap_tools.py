import json
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from legion.reports._strategy import StrategyReport
from legion.core._home import checked_home, legion_home
from legion.core._launch_record import GuardianLaunch
from legion.core._strategy_models import ActivityLog
from legion.mcp._fastmcp import set_tool_schema
from legion.mcp._paging import (
    Page,
    PageBudget,
    PageNumber,
    folder_key_of,
    paged,
)
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext, chat_folder, page_launch
from legion.services.strategy import StrategyError
from legion.services.strategy import activity as read_activity
from legion.services.strategy._read import FinishRefusalError
from legion.services.strategy._write import write_request
from legion.services.strategy._write_inputs import Group, input_schema


ROADMAP_WRITES: dict[str, Group] = {"goals_write": "goals", "backlog_write": "backlog"}


async def _read_strategy(
    home: Path | None,
    launch: GuardianLaunch | None,
    group: Group,
    action: str,
    identifier: str | None,
    all_items: bool,
    repo: str | None,
    page: int,
    tag: str | None,
    max_tokens: int | None,
) -> dict[str, object] | Page:
    if (action == "show") != (identifier is not None):
        raise ValueError("id is required for show and not allowed for list")
    folder = Path(repo) if repo is not None else chat_folder(launch)
    selected_home = await finish_in_thread(lambda: checked_home(home))

    async def produce() -> dict[str, object]:
        reading = await finish_in_thread(lambda: StrategyReport(group, folder, all_items, identifier, home=selected_home).read())
        return reading.data.model_dump(mode="json", by_alias=True)

    scope = [action, identifier, all_items, await folder_key_of(folder), page_launch(launch)]
    return await paged(group, produce, home=legion_home(selected_home), scope=scope, page=page, tag=tag, max_tokens=max_tokens)


def add_roadmap_tools(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="List goals with finished milestone task counts, or show a goal by id or unique title part, a milestone by exact id, "
        "or a task by milestone ID/number. A show names the item's artifacts and notes file. Includes file tags. Use all=true to read history.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def goals(
        ctx: ToolContext,
        action: Literal["list", "show"],
        id: str | None = None,
        all: bool = False,
        repo: str | None = None,
        page: PageNumber = 1,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> dict[str, object] | Page:
        return await _read_strategy(home, ctx.launch, "goals", action, id, all, repo, page, tag, max_tokens)

    @server.tool(
        description="List the backlog, or show one item by id, with the tag of each file read. all=true adds closed items from history.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def backlog(
        ctx: ToolContext,
        action: Literal["list", "show"],
        id: str | None = None,
        all: bool = False,
        repo: str | None = None,
        page: PageNumber = 1,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> dict[str, object] | Page:
        return await _read_strategy(home, ctx.launch, "backlog", action, id, all, repo, page, tag, max_tokens)

    @server.tool(
        description="Read the roadmap changes made since a tag, oldest first, from the activity log. A tag older than the log, or none, answers read fresh.",
        annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False),
    )
    async def activity(
        ctx: ToolContext,
        since: str,
        repo: str | None = None,
        page: PageNumber = 1,
        tag: str | None = None,
        max_tokens: PageBudget = None,
    ) -> ActivityLog | Page:
        folder = Path(repo) if repo is not None else chat_folder(ctx.launch)
        owner_home = await finish_in_thread(lambda: legion_home(checked_home(home)))

        async def produce() -> ActivityLog:
            return await finish_in_thread(lambda: read_activity(folder, since))

        scope = [since, await folder_key_of(folder), page_launch(ctx.launch)]
        return await paged("activity", produce, home=owner_home, scope=scope, page=page, tag=tag, max_tokens=max_tokens)

    async def change_strategy(group: Group, arguments: dict[str, object], ctx: ToolContext) -> CallToolResult:
        try:
            caller = ctx.caller
            stores = ctx.stores
            result = await finish_in_thread(lambda: write_request(group, arguments, stores, caller))
        except StrategyError as error:
            if isinstance(error, FinishRefusalError) or str(error).startswith("Input validation error:"):
                return CallToolResult(isError=True, content=[TextContent(type="text", text=str(error))], structuredContent={})
            raise ValueError(str(error)) from None
        return CallToolResult(content=[TextContent(type="text", text=json.dumps(result, indent=2, ensure_ascii=False))], structuredContent=result)

    writes = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)

    @server.tool(
        description="Change goals, milestones or tasks and commit the result. See action for fields and tags for the read receipts.",
        annotations=writes,
    )
    async def goals_write(ctx: ToolContext, arguments: dict[str, object]) -> Annotated[CallToolResult, dict[str, object]]:
        return await change_strategy("goals", arguments, ctx)

    @server.tool(
        description="Change the backlog and commit the result. See action for fields and tags for the read receipts.",
        annotations=writes,
    )
    async def backlog_write(ctx: ToolContext, arguments: dict[str, object]) -> Annotated[CallToolResult, dict[str, object]]:
        return await change_strategy("backlog", arguments, ctx)

    for name, group in ROADMAP_WRITES.items():
        set_tool_schema(server, name, input_schema(group))
