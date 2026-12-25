from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import time

from legion.core._home import same_path
from legion.services.post._envelope import Envelope
from legion.services.post._inbox_models import (
    ATTENTION_SECONDS,
    INBOX_LIMIT,
    InboxLetter,
    InboxListing,
    InboxRequest,
    InboxRow,
)
from legion.services.post._mailbox import Mailbox
from legion.services.post._owner_inbox import OwnerInbox
from legion.services.post._queue import Queue
from legion.services.sessions._session import activity_text


class Inbox:
    def __init__(
        self,
        post: OwnerInbox,
        queue: Queue,
        known: Callable[[Mailbox], bool],
        activity: Callable[[str], datetime | None],
        clock: Callable[[], float] = time,
    ) -> None:
        self.post = post
        self.queue = queue
        self.known = known
        self.activity = activity
        self.clock = clock

    def rows(self, envelopes: Iterable[Envelope]) -> Iterator[InboxRow]:
        now = datetime.fromtimestamp(self.clock(), UTC)
        destinations: dict[str, bool] = {}
        for letter in envelopes:
            reason = ""
            destination = letter.destination
            waiting_since = letter.saved_at if letter.waiting_since is None else letter.waiting_since
            if letter.state != "done":
                if not (destination.guardian or destination.repository):
                    reason = "Choose a Guardian"
                else:
                    if destination.key not in destinations:
                        destinations[destination.key] = self.known(destination)
                    if not destinations[destination.key]:
                        address = destination.guardian or (destination.repository.name if destination.repository else "")
                        reason = f"{address} is deleted"
                    elif letter.state == "new" and now.timestamp() - waiting_since >= ATTENTION_SECONDS:
                        age = activity_text(datetime.fromtimestamp(waiting_since, UTC), now).removeprefix("active ")
                        reason = f"Waiting since {age}" if age == "yesterday" else f"Waiting {age.removesuffix(' ago')}"
                    elif letter.taken_at is not None and now.timestamp() - letter.taken_at >= ATTENTION_SECONDS:
                        activity = self.activity(letter.taken_session or "")
                        last = f"last {activity_text(activity, now)}" if activity else "last activity unavailable"
                        reason = f"Taken by {letter.taken_guardian}, {last}"
            yield InboxRow.model_validate(letter.model_dump() | {"reason": reason, "revision": letter.revision})

    def list(self, query: InboxRequest, *, owner: bool = True) -> InboxListing:
        read_at = self.clock()
        envelopes = self.post.envelopes(finished=query.action == "finished")
        if query.action == "finished":
            envelopes = [letter for letter in envelopes if letter.done_at is not None and letter.done_at <= read_at]
            now = datetime.fromtimestamp(read_at, UTC)
            keep_days = self.post.finished_days()
            selected = [row for row in self.rows(envelopes) if finished_matches(row, query, now, keep_days)]
            return InboxListing(
                letters=selected if owner else selected[:INBOX_LIMIT],
                total=len(selected),
                finished_bytes=sum(letter.size for letter in envelopes) if owner else 0,
                read_at=read_at if owner else None,
                keep_days=keep_days,
            )
        rows = list(self.rows(envelopes))
        attention = [row for row in rows if row.reason]
        other_count = len(rows) - len(attention)
        selected = attention + [row for row in rows if not row.reason] if query.action == "all" else attention
        visible = selected if owner and query.action == "list" else selected[:INBOX_LIMIT]
        return InboxListing(
            letters=visible,
            total=len(selected),
            other_count=other_count,
            keep_days=self.post.finished_days(),
            read_at=read_at if owner else None,
            outgoing_count=self.queue.waiting_count(read_at) if owner and query.action == "list" else 0,
        )

    def current(self, letter_id: str) -> InboxRow | None:
        return next(self.rows(self.post.envelopes(letter_id=letter_id)), None)

    def open(self, letter_id: str) -> InboxLetter:
        letter = self.post.letter(letter_id)
        row = next(self.rows([letter.envelope]))
        return InboxLetter(
            row=row,
            manifest=letter.manifest,
            replies=list(self.rows(self.post.envelopes(reply_to=letter_id))),
            what_comes_in=letter.envelope.what_comes_in,
        )


def repository_matches(path: Path | None, selected: Path | None) -> bool:
    return selected is None or (path is not None and same_path(path, selected))


def finished_matches(row: InboxRow, query: InboxRequest, now: datetime, keep_days: int | None) -> bool:
    # The kept time counts in hours and can touch one date more, so asking for all of it filters nothing.
    # With one day kept, 1 asks for today.
    days = None if query.days is None or (keep_days is not None and query.days >= max(keep_days, 2)) else query.days
    return (
        row.done_at is not None
        and (days is None or datetime.fromtimestamp(row.done_at, UTC).astimezone().date() >= now.astimezone().date() - timedelta(days=days - 1))
        and (query.guardian is None or query.guardian in (row.destination.guardian, row.taken_guardian))
        and repository_matches(row.destination.repository, query.repository)
    )
