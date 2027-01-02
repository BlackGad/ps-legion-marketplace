from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Literal

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from legion.core._place import find_place
from legion.core._settings_models import MAX_FINISHED_LETTER_DAYS
from legion.host._post_client import PostClient, PostReceipt, post_http
from legion.mcp._fastmcp import close_tool_schemas
from legion.mcp._paging import (
    Page,
    PageBudget,
    PageNumber,
    paged,
)
from legion.mcp._progress import progress_sender
from legion.mcp._threading import finish_in_thread
from legion.mcp._tool_context import ToolContext, chat_folder
from legion.services.artifacts import guardian_packs, project_packs
from legion.services.artifacts._artifact_file import ArtifactFile
from legion.services.artifacts._packs import PackNotFoundError
from legion.services.post.channels import (
    Filters,
    OrderAnswer,
    ReceiptFields,
    SendReceipt,
)
from legion.services.post.letters import (
    REVISION_PATTERN,
    Envelope,
    GuardianName,
    InboxChanged,
    InboxLetter,
    InboxListing,
    InboxRequest,
    InboxSelection,
    Letter,
    LetterId,
    Mailbox,
    PostError,
)
from legion.services.repository._repository import require_launch


class InboxPage(BaseModel):
    letters: list[Envelope]
    next: int | None


class SavedAttachment(BaseModel):
    path: str


class PagedReceipt(ReceiptFields):
    current: Page


def with_post[T](ctx: ToolContext, operation: Callable[[PostClient], T]) -> T:
    launch = require_launch(ctx.caller)
    with post_http(30) as http:
        return operation(PostClient(http, ctx.stores.home, launch))


async def paged_topics(
    ctx: ToolContext,
    place: Path | None,
    produce: Callable[[], Awaitable[Filters]],
    page: int = 1,
    tag: str | None = None,
    max_tokens: int | None = None,
) -> Filters | Page:
    launch = require_launch(ctx.caller)
    scope = [launch.launch_id, "topics", None if place is None else str(place)]
    return await paged("inbox", produce, home=ctx.stores.home, scope=scope, page=page, tag=tag, max_tokens=max_tokens)


async def first_page(ctx: ToolContext, place: Path | None, receipt: SendReceipt, current: Filters) -> SendReceipt | PagedReceipt:
    async def produce() -> Filters:
        return current

    shown = await paged_topics(ctx, place, produce)
    if isinstance(shown, Filters):
        return receipt
    answer = f"{receipt.answer} Read the other pages with action topics and the same repo."
    return PagedReceipt(**receipt.model_dump(exclude={"current", "answer"}), current=shown, answer=answer)


async def inbox(
    ctx: ToolContext,
    action: Literal["waiting", "read", "taken", "others", "save", "topics", "order"] = "waiting",
    letter_id: str | None = None,
    part_id: str | None = None,
    path: str | None = None,
    repo: str | None = None,
    after: Annotated[int, Field(ge=0, lt=2**63)] = 0,
    limit: Annotated[int, Field(ge=1, le=100)] = 100,
    page: PageNumber = 1,
    tag: str | None = None,
    max_tokens: PageBudget = None,
) -> InboxPage | Letter | SavedAttachment | Filters | Page | OrderAnswer:
    if action == "topics":
        place = chat_folder(ctx.launch) / repo if repo is not None else None

        async def produce() -> Filters:
            return await finish_in_thread(lambda: with_post(ctx, lambda post: post.filters(place)))

        return await paged_topics(ctx, place, produce, page, tag, max_tokens)

    def read(post: PostClient) -> InboxPage | Letter | SavedAttachment | OrderAnswer:
        if action == "order" and letter_id:
            # A blank repo means none, not the folder of the session.
            return post.order(letter_id, chat_folder(ctx.launch) / repo if repo and repo.strip() else None)
        if action == "read" and letter_id:
            return post.read(letter_id)
        if action == "save" and letter_id and part_id and path:
            target = chat_folder(ctx.launch) / path
            post.save(letter_id, part_id, target)
            return SavedAttachment(path=str(target))
        if action in ("waiting", "taken", "others"):
            letters = post.list_letters(action, after, limit)
            return InboxPage(letters=letters, next=letters[-1].sequence if len(letters) == limit else None)
        raise PostError("Read and order need a letter ID. Save also needs a part ID and a path.")

    return await finish_in_thread(lambda: with_post(ctx, read))


def change_letter(post: PostClient, action: str, letter_id: str, note: str | None, taken_at: float | None) -> Letter | Envelope:
    if action == "take":
        return post.take(letter_id)
    if action == "done":
        return post.change(letter_id, "done", {"note": note})
    if taken_at is None:
        raise PostError("Put back needs the letter's taken_at")
    return post.change(letter_id, "put-back", {"taken_at": taken_at})


def artifact_files(ctx: ToolContext, folder: Path, identifier: str) -> Sequence[ArtifactFile]:
    launch = require_launch(ctx.caller)
    home = ctx.stores.home
    place = find_place(folder, home)
    if place.sealed:
        with suppress(PackNotFoundError):
            return project_packs(place.main).files_to_send(identifier)
    return guardian_packs(home, launch.guardian).files_to_send(identifier)


async def inbox_write(
    ctx: ToolContext,
    action: Literal["send", "answer", "tell_topics", "take", "done", "put_back", "react"],
    letter_id: str | None = None,
    guardian: GuardianName | None = None,
    repo: str | None = None,
    text: str = "",
    files: list[str] | None = None,
    artifact: str | None = None,
    message_id: str | None = None,
    note: str | None = None,
    version: str | None = None,
    text_ids: list[str] | None = None,
    taken_at: Annotated[float, Field(allow_inf_nan=False)] | None = None,
    emoji: str | None = None,
) -> PostReceipt | SendReceipt | PagedReceipt | Letter | Envelope | str:
    progress = progress_sender(ctx)
    place = chat_folder(ctx.launch) / repo if repo is not None else None

    def write(post: PostClient) -> PostReceipt | SendReceipt | Letter | Envelope | str:
        folder = chat_folder(ctx.launch)
        if action in ("send", "answer", "tell_topics"):
            paths: list[Path | ArtifactFile] = [folder / path for path in files or []]
            if artifact is not None:
                paths.extend(artifact_files(ctx, folder, artifact))
            if not text.strip() and not paths:
                raise PostError("Post needs text or files")
            if progress is not None and paths:
                progress("Sending files...")
            if action == "tell_topics":
                assert version is not None  # Required by action validation.
                return post.send_topics(text, paths, message_id, version=version, repository=place, text_ids=frozenset(text_ids or ()))
            if action == "answer":
                if not letter_id:
                    raise PostError("Answer needs the letter ID")
                source = post.read(letter_id, show_emojis=False).envelope.source
                if source is None:
                    return post.send_topics(text, paths, message_id, reply_to=letter_id)
                destination = source
            else:
                if guardian is None and repo is None:
                    raise PostError("Choose a Guardian or repository for the letter")
                destination = Mailbox(guardian=guardian, repository=place)
            return post.send(destination, text, paths, message_id, letter_id if action == "answer" else None)
        if not letter_id:
            raise PostError("Use the letter ID from inbox")
        if action == "react":
            assert emoji is not None  # Required by action validation.
            post.react(letter_id, emoji)
            return "Sent."
        return change_letter(post, action, letter_id, note, taken_at)

    result = await finish_in_thread(lambda: with_post(ctx, write))
    if isinstance(result, SendReceipt) and result.current is not None:
        return await first_page(ctx, place, result, result.current)
    return result


async def inbox_owner(
    ctx: ToolContext,
    action: Literal["list", "finished", "open", "give", "put_back", "delete"],
    letter_id: LetterId | None = None,
    revision: Annotated[str, Field(pattern=REVISION_PATTERN)] | None = None,
    guardian: GuardianName | None = None,
    repo: str | None = None,
    days: Annotated[int, Field(ge=1, le=MAX_FINISHED_LETTER_DAYS)] | None = None,
) -> InboxListing | InboxLetter | InboxChanged:
    def use(post: PostClient) -> InboxListing | InboxLetter | InboxChanged:
        if action in ("list", "finished"):
            repository = chat_folder(ctx.launch) / repo if repo else None
            return post.inbox(InboxRequest(action=action, guardian=guardian, repository=repository, days=days), InboxListing)
        if not letter_id:
            raise PostError("Use the letter ID from the Inbox")
        if action == "open":
            return post.inbox(InboxRequest(action=action, letter_id=letter_id), InboxLetter)
        if revision is None:
            raise PostError("Use the revision shown for the letter")
        selection = InboxSelection(letter_id=letter_id, revision=revision)
        return post.inbox(InboxRequest(action=action, selection=selection, guardian=guardian), InboxChanged)

    return await finish_in_thread(lambda: with_post(ctx, use))


def add_inbox_tools(server: FastMCP) -> None:
    server.add_tool(
        inbox,
        description=(
            "List waiting letters, letters you took or letters held by other sessions. Read one by ID, or save a file by part ID and path. An existing file is replaced. "
            "topics: what the owner's topics want for repo, with IDs, and the list version at the end. "
            "order: whether the letter may approve for repo, not what it approves; see Orders in legion-overseer's references/inbox.md."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True),
    )
    server.add_tool(
        inbox_write,
        description=(
            "Take a new letter before working on it. Post adds 👀 when its talk topic supports emojis. Use react to replace it. "
            "Answer a letter after you take it, also after your Guardian finishes it. If it needs an answer, send it before done, unless the news comes later. To put it back, pass taken_at. "
            "Send, answer and tell_topics can copy files by artifact ID. Legion looks in the current project, then in your own artifacts. "
            "tell_topics sends news to the owner's topics once per subject: pass the list version, every ID that fits and the same repo."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True),
    )
    server.add_tool(
        inbox_owner,
        description=(
            "Inbox actions across Guardians, on the owner's request. A change takes their words in this window or an order: see Owner Inbox actions in legion-overseer's references/inbox.md. "
            "List letters needing the owner or finished letters, open one by ID, or give, put back or delete one with the ID and revision you saw."
        ),
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False),
    )
    close_tool_schemas(server, "inbox", "inbox_write", "inbox_owner")
