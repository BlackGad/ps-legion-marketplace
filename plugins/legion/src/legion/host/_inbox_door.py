from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Literal

from fastapi import FastAPI, Request

from legion.core._launch_record import GuardianLaunch
from legion.host._post_file import PostFile, stream_file
from legion.host._post_metadata import read_post_data
from legion.host._post_notices import PostNotices
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import Queue
from legion.services.post.letters import (
    ExpiringLetters,
    InboxChanged,
    InboxLetter,
    InboxListing,
    InboxRequest,
    InboxSelection,
    Mailbox,
    OwnerInbox,
    PostError,
    Work,
)


def change_letter(
    inbox: OwnerInbox,
    guardians: GuardianStore,
    notices: PostNotices,
    selection: InboxSelection,
    action: Literal["give", "put_back", "delete"],
    guardian: str | None,
    *,
    confirm: Callable[[], None] | None = None,
) -> InboxChanged:
    destination = Mailbox(guardian=guardian).known(guardians) if action == "give" else None
    if confirm is not None:
        confirm()
    revision = None if action == "delete" else inbox.move(selection, destination)
    changed = inbox.change(selection, "delete") if action == "delete" else revision is not None
    if revision is not None and (letter := inbox.envelope(selection.letter_id)):
        if letter.from_dashboard and letter.reply_session:
            notices.answer(letter.destination, letter.reply_session)
        else:
            notices.start(letter.destination, "", None)
    current = None if changed else inbox.current(selection.letter_id)
    reason = None
    if destination and current and current.revision == selection.revision and current.destination.guardian == destination.guardian:
        reason = "This Guardian already has the letter."
    return InboxChanged(changed=changed, revision=revision, current=current, reason=reason)


@dataclass(eq=False)
class InboxDoor:
    verify: Callable[[Request], GuardianLaunch]
    work: Work
    notices: PostNotices
    guardians: GuardianStore
    owner_inbox_store: OwnerInbox
    queue: Queue

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/owner/inbox", self.owner_inbox, methods=["POST"], response_model=None, include_in_schema=False)
        app.add_api_route("/post/guardian/inbox", self.guardian_inbox, methods=["POST"], response_model=None, include_in_schema=False)

    async def owner_inbox(self, request: Request) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        return await self._inbox_request(request, owner=True)

    async def guardian_inbox(self, request: Request) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        return await self._inbox_request(request, owner=False)

    async def _inbox_request(self, request: Request, *, owner: bool) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        query = await read_post_data(request, InboxRequest, "Post needs a valid Inbox request")
        inbox = self.owner_inbox_store

        def perform() -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters:
            if not owner:
                self.verify(request)
            action = query.action
            if owner and action == "count":
                return InboxListing(letters=[], total=inbox.ids().count)
            if action in ("list", "finished") or (owner and action == "all"):
                return inbox.list(query, owner=owner)
            if owner and action == "expiring" and query.days is not None:
                return inbox.expiring(query.days)
            if owner and action == "delete_finished" and query.oldest is not None and query.read_at is not None:
                return InboxChanged(changed=inbox.delete_finished(query.oldest, query.read_at))
            if owner and action == "delete_outgoing" and query.read_at is not None:
                return InboxChanged(changed=self.queue.discard_waiting(query.read_at))
            if action == "open" and query.letter_id:
                return inbox.open(query.letter_id)
            if action in ("give", "put_back", "delete") and query.selection:
                return change_letter(inbox, self.guardians, self.notices, query.selection, action, query.guardian)
            raise PostError("Choose an Inbox action and supply its letter ID and revision")

        if owner and query.action == "file" and query.letter_id and query.part_id:
            return await stream_file(request, self.work, partial(inbox.attachment, query.letter_id, query.part_id))
        return await self.work(perform)
