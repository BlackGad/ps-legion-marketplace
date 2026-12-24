from pathlib import Path

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from legion.cli.reports._limits import LimitsReport
from legion.core._home import checked_home
from legion.mcp._threading import finish_in_thread
from legion.services.limits import AccountLimits


def add_limits_tool(server: FastMCP, home: Path | None) -> None:
    @server.tool(
        description="Check quota live for named accounts and show running member counts. Each call returns that call's reading, or unknown with the reason.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=True),
    )
    async def limits(accounts: list[str]) -> list[AccountLimits]:
        if not accounts:
            raise ValueError("name at least one account")
        return (await finish_in_thread(lambda: LimitsReport(checked_home(home), accounts, all_accounts=False).read())).data
