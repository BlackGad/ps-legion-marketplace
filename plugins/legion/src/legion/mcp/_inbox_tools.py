from collections.abc import Callable
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from legion.host._post_client import PostClient, PostReceipt, post_http
from legion.mcp._fastmcp import close_tool_schemas
from legion.mcp._progress import progress_sender
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext, chat_folder
from legion.services.post import (
    Envelope,
    Letter,
    Mailbox,
    PostError,
    SendReceipt,
)
from legion.services.repository._repository import require_launch


class InboxPage(BaseModel):
    letters: list[Envelope]
    next: int | None


class SavedAttachment(BaseModel):
    path: str


def with_post[T](ctx: ToolContext, operation: Callable[[PostClient], T]) -> T:
    launch = require_launch(ctx.caller)
    with post_http(30) as http:
        return operation(PostClient(http, ctx.stores.home, launch))


async def inbox(
    ctx: ToolContext,
    action: Literal["waiting", "read", "taken", "others", "save"] = "waiting",
    letter_id: str | None = None,
    part_id: str | None = None,
    path: str | None = None,
    after: Annotated[int, Field(ge=0, lt=2**63)] = 0,
    limit: Annotated[int, Field(ge=1, le=100)] = 100,
) -> InboxPage | Letter | SavedAttachment:
    def read(post: PostClient) -> InboxPage | Letter | SavedAttachment:
        if action == "read" and letter_id:
            return post.read(letter_id)
        if action == "save" and letter_id and part_id and path:
            target = chat_folder(ctx.launch) / path
            post.save(letter_id, part_id, target)
            return SavedAttachment(path=str(target))
        if action in ("waiting", "taken", "others"):
            letters = post.list_letters(action, after, limit)
            return InboxPage(letters=letters, next=letters[-1].sequence if len(letters) == limit else None)
        raise PostError("Read needs a letter ID. Save also needs a part ID and a path.")

    return await finish_in_thread(lambda: with_post(ctx, read))


async def inbox_write(
    ctx: ToolContext,
    action: Literal["send", "answer", "take", "done", "put_back"],
    letter_id: str | None = None,
    guardian: Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]*$")] | None = None,
    repo: str | None = None,
    text: str = "",
    files: list[str] | None = None,
    message_id: str | None = None,
    note: str | None = None,
    taken_at: Annotated[float, Field(allow_inf_nan=False)] | None = None,
) -> PostReceipt | SendReceipt | Letter | Envelope:
    progress = progress_sender(ctx)

    def write(post: PostClient) -> PostReceipt | SendReceipt | Letter | Envelope:
        folder = chat_folder(ctx.launch)
        if action in ("send", "answer"):
            if not text.strip() and not files:
                raise PostError("A letter needs text or files")
            paths = [folder / path for path in files or []]
            if progress is not None and paths:
                progress("Sending letter files...")
            if action == "answer":
                if not letter_id:
                    raise PostError("Answer needs the letter ID")
                source = post.read(letter_id).envelope.source
                if source is None:
                    return post.answer_topic(letter_id, text, paths, message_id)
                destination = source
            else:
                if guardian is None and repo is None:
                    raise PostError("Choose a Guardian or repository for the letter")
                destination = Mailbox(guardian=guardian, repository=folder / repo if repo is not None else None)
            return post.send(destination, text, paths, message_id, letter_id if action == "answer" else None)
        if not letter_id:
            raise PostError("Use the letter ID from inbox")
        if action == "take":
            return post.take(letter_id)
        if action == "done":
            return post.change(letter_id, "done", {"note": note})
        if taken_at is None:
            raise PostError("Put back needs the letter's taken_at")
        return post.change(letter_id, "put-back", {"taken_at": taken_at})

    return await finish_in_thread(lambda: with_post(ctx, write))


def add_inbox_tools(server: FastMCP) -> None:
    server.add_tool(
        inbox,
        description="List waiting letters, letters you took or letters held by other sessions. Read one by ID, or save a file by part ID and path. An existing file is replaced.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    server.add_tool(
        inbox_write,
        description="Send a letter, or take one before working on it. Answer while you hold it, then mark it done, or put it back with its taken_at.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
    )
    close_tool_schemas(server, "inbox", "inbox_write")
