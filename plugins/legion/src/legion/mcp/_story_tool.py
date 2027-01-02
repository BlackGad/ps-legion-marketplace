# The story a Guardian window tells on the dashboard.
import os
import time
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from unicodedata import category

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from legion.core._home import checked_home, legion_home
from legion.core._launch_record import LAUNCH_ID, read_guardian_launch
from legion.core._launch_writer import current_launch, publish_launch
from legion.mcp._fastmcp import close_tool_schemas
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext
from legion.services.sessions._session_handoff import shown_text
from legion.services.sessions._session_store import OwnerTitleError

# About 120 words.
_LIMIT = 900


def _checked_story(text: str) -> str:
    text = text.replace("\r\n", "\n")
    if any(category(char) in {"Cc", "Cf", "Cs"} and char not in "\n\u200c\u200d" for char in text):
        raise ValueError("The story has control characters. Use plain text and line breaks.")
    saved = "\n".join(shown_text(line) for line in text.strip().split("\n"))
    if not saved:
        raise ValueError("The story is empty.")
    # A removed link can be longer than its word, so the saved text is measured.
    if len(saved) > _LIMIT:
        raise ValueError(f"The story is too long: at most {_LIMIT} characters, about 120 words.")
    return saved


def add_story_tool(server: FastMCP, home: Path | None) -> None:
    launch = None
    with suppress(OSError, RuntimeError, ValueError):
        launch = read_guardian_launch(legion_home(checked_home(home)), os.environ.get(LAUNCH_ID, ""))
    if launch is None:
        return

    @server.tool(
        description=(
            "Update this window's story and session title in one call. Pass your call ID as session, a short title that names the work in a few plain words, "
            "and the new story as text in simple English. Use the title for the work, and the story for its state. A title the owner gave stays in place."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
        structured_output=False,
    )
    async def story(ctx: ToolContext, title: str, text: str) -> str:
        launch = ctx.caller
        if launch is None or not launch.call_id:
            raise ValueError("Pass your call ID as session.")
        if launch.open_chat:
            raise ValueError("A story stands only on a window that legion opened.")
        checked = _checked_story(text)

        def save() -> str:
            stores = ctx.stores
            if current_launch(stores.home, launch) is None:
                raise ValueError("Legion cannot read this window's record.")
            saved = "Story and title saved."
            title_status = "The session title is set."
            try:
                stores.sessions.rename_session(launch.session_id, title, by_owner=False)
            except OwnerTitleError:
                title_status = "The owner's title stayed in place."
                saved = "Story saved. The owner set this title, so it stayed in place."
            try:
                found = current_launch(stores.home, launch)
                if found is None:
                    raise ValueError("Legion cannot read this window's record.")
                publish_launch(stores.home, replace(found, story=checked, story_at=time.time()))
            except (OSError, RuntimeError, ValueError):
                raise ValueError(f"{title_status} Legion could not save the story for this window.") from None
            return saved

        return await finish_in_thread(save)

    close_tool_schemas(server, "story")
