# The story that a Guardian tells on the dashboard. The tool exists only when the owner turned the option on.
import time
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from unicodedata import category

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from legion.core._home import checked_home, legion_home
from legion.core._launch_record import read_guardian_launch
from legion.core._launch_writer import publish_launch
from legion.core._settings_io import guardian_story
from legion.mcp._fastmcp import close_tool_schemas
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext
from legion.services.sessions._session_handoff import shown_text

# About 120 words.
_LIMIT = 900


def _checked_story(text: str) -> str:
    text = text.replace("\r\n", "\n").strip()
    if not text:
        raise ValueError("The story is empty.")
    if len(text) > _LIMIT:
        raise ValueError(f"The story is too long: at most {_LIMIT} characters, about 120 words.")
    if any(category(char) in {"Cc", "Cf", "Cs"} and char not in "\n\u200c\u200d" for char in text):
        raise ValueError("The story has control characters. Use plain text and line breaks.")
    return "\n".join(shown_text(line) for line in text.split("\n"))


def add_story_tool(server: FastMCP, home: Path | None) -> None:
    on = False
    with suppress(OSError, RuntimeError, ValueError):
        on = guardian_story(legion_home(checked_home(home)))
    if not on:
        return

    @server.tool(
        description="Tell the owner the story of your work on the dashboard, in simple English. Pass your call ID as session. It replaces the story of this window.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
        structured_output=False,
    )
    async def story(ctx: ToolContext, text: str) -> str:
        launch = ctx.caller
        if launch is None or not launch.call_id:
            raise ValueError("Pass your call ID as session.")
        if launch.open_chat:
            raise ValueError("A story stands only on a window that legion opened.")
        checked = _checked_story(text)

        def save() -> None:
            found = read_guardian_launch(ctx.stores.home, launch.launch_id, strict_io=True)
            if found is None:
                raise ValueError("Legion cannot read this window's record.")
            publish_launch(ctx.stores.home, replace(found, story=checked, story_at=time.time()))

        await finish_in_thread(save)
        return "Story saved."

    close_tool_schemas(server, "story")
