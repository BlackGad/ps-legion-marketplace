# Proves Legion's tools by use: starts the server as a coding tool does, lists its tools and calls `status`.
from typing import TextIO

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def status_answers(command: list[str], env: dict[str, str], folder: str, seconds: float, errors: TextIO) -> bool:
    server = StdioServerParameters(command=command[0], args=command[1:], env=env, cwd=folder)
    with anyio.fail_after(seconds):
        async with stdio_client(server, errlog=errors) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            listed = {tool.name for tool in (await session.list_tools()).tools}
            if "status" not in listed:
                return False
            # The whole answer at once: a page would leave a saved copy behind.
            answer = await session.call_tool("status", {"max_tokens": 0})
            overview = (answer.structuredContent or {}).get("result", {})
            return not answer.isError and "legion" in overview and "issues" in overview
