import contextlib
from collections.abc import Callable

import anyio
from mcp.server.fastmcp import Context


def progress_sender(ctx: Context, *, limit_check: bool = False) -> Callable[[str], None] | None:
    meta = ctx.request_context.meta
    if meta is None or meta.progressToken is None:
        return None
    # Takeover probes use their own thread pool.
    token = anyio.lowlevel.current_token()
    updates = 0

    async def notify(message: str) -> None:
        nonlocal updates
        updates += 1
        with anyio.move_on_after(1, shield=True), contextlib.suppress(anyio.BrokenResourceError, anyio.ClosedResourceError):
            await ctx.report_progress(updates, message=f"Checking limits for {message}..." if limit_check else message)

    def send(message: str) -> None:
        anyio.from_thread.run(notify, message, token=token)

    return send
