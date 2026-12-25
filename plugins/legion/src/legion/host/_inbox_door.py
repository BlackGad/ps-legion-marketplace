from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from fastapi import FastAPI, Request
from pydantic import ValidationError

from legion.host._post_file import PostFile, stream_file
from legion.host._post_metadata import read_metadata
from legion.host._post_notices import PostNotices
from legion.host._session_caller import SessionCaller
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import Queue
from legion.services.post.letters import (
    ExpiringLetters,
    Inbox,
    InboxChanged,
    InboxLetter,
    InboxListing,
    InboxRequest,
    Mailbox,
    OwnerInbox,
    PostError,
    Work,
)


@dataclass(eq=False)
class InboxDoor:
    caller: SessionCaller
    work: Work
    notices: PostNotices
    guardians: GuardianStore
    owner_inbox_store: Callable[[], OwnerInbox]
    inbox: Callable[[], Inbox]
    queue: Callable[[], Queue]
    known: Callable[[Mailbox], bool]

    def mount(self, app: FastAPI) -> None:
        app.add_api_route("/post/owner/inbox", self.owner_inbox, methods=["POST"], response_model=None)
        app.add_api_route("/post/guardian/inbox", self.guardian_inbox, methods=["POST"], response_model=None)

    async def owner_inbox(self, request: Request) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        return await self._inbox_request(request, owner=True)

    async def guardian_inbox(self, request: Request) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        await self.work(partial(self.caller.verify, request))
        return await self._inbox_request(request, owner=False)

    async def _inbox_request(self, request: Request, *, owner: bool) -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters | PostFile:
        body = await read_metadata(request)
        try:
            query = InboxRequest.model_validate_json(body)
        except ValidationError:
            raise PostError("Post needs a valid Inbox request") from None
        owner_inbox = self.owner_inbox_store()
        inbox = self.inbox()

        def perform() -> InboxListing | InboxLetter | InboxChanged | ExpiringLetters:
            action = query.action
            if owner and action == "count":
                return InboxListing(letters=[], total=owner_inbox.ids(self.known).count)
            if action in ("list", "finished") or (owner and action == "all"):
                return inbox.list(query, owner=owner)
            if owner and action == "expiring" and query.days is not None:
                return owner_inbox.expiring(query.days)
            if owner and action == "delete_finished" and query.oldest is not None and query.read_at is not None:
                return InboxChanged(changed=owner_inbox.delete_finished(query.oldest, query.read_at))
            if owner and action == "delete_outgoing" and query.read_at is not None:
                return InboxChanged(changed=self.queue().discard_waiting(query.read_at))
            if action == "open" and query.letter_id:
                return inbox.open(query.letter_id)
            if action in ("give", "put_back", "delete") and query.selection:
                destination = None
                if action == "give":
                    destination = Mailbox(guardian=query.guardian).known(self.guardians)
                changed = owner_inbox.change(query.selection, action, destination.guardian if destination else None)
                current = inbox.current(query.selection.letter_id) if action != "delete" or not changed else None
                if changed and current is not None:
                    self.notices.start(current.destination, "", None)
                reason = None
                if not changed and destination and current and current.revision == query.selection.revision and current.destination.guardian == destination.guardian:
                    reason = "This Guardian already has the letter."
                return InboxChanged(changed=changed, current=None if changed else current, reason=reason)
            raise PostError("Choose an Inbox action and supply its letter ID and revision")

        if owner and query.action == "file" and query.letter_id and query.part_id:
            return await stream_file(request, self.work, partial(owner_inbox.attachment, query.letter_id, query.part_id))
        return await self.work(perform)
