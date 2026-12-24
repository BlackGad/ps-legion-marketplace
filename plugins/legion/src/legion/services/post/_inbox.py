from collections.abc import Callable, Iterable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import time

from legion.core._home import same_path
from legion.services.post._envelope import Envelope
from legion.services.post._inbox_models import (
    InboxLetter,
    InboxListing,
    InboxRequest,
    InboxRow,
)
from legion.services.post._mailbox import Mailbox
from legion.services.post._post import Post
from legion.services.sessions._session import activity_text


class Inbox:
    def __init__(
        self,
        post: Post,
        known: Callable[[Mailbox], bool],
        activity: Callable[[str], datetime | None],
        clock: Callable[[], float] = time,
    ) -> None:
        self.post = post
        self.known = known
        self.activity = activity
        self.clock = clock

    def attention(self) -> list[InboxRow]:
        return [row for row in self.rows(self.post.inbox_envelopes()) if row.reason]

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
                    elif letter.state == "new" and now.timestamp() - waiting_since >= 86400:
                        age = activity_text(datetime.fromtimestamp(waiting_since, UTC), now).removeprefix("active ")
                        reason = f"Waiting since {age}" if age == "yesterday" else f"Waiting {age.removesuffix(' ago')}"
                    elif letter.taken_at is not None and now.timestamp() - letter.taken_at >= 86400:
                        activity = self.activity(letter.taken_session or "")
                        last = f"last {activity_text(activity, now)}" if activity else "last activity unavailable"
                        reason = f"Taken by {letter.taken_guardian}, {last}"
            yield InboxRow.model_validate(letter.model_dump() | {"reason": reason, "revision": letter.revision})

    def list(self, query: InboxRequest) -> InboxListing:
        rows = list(self.rows(self.post.inbox_envelopes(finished=query.action == "finished")))
        if query.action == "finished":
            now = datetime.fromtimestamp(self.clock(), UTC)
            selected = [row for row in rows if finished_matches(row, query, now)]
            return InboxListing(letters=selected, finished_bytes=self.post.inbox_size(rows))
        attention = [row for row in rows if row.reason]
        other = [row for row in rows if not row.reason]
        return InboxListing(letters=attention + other if query.action == "all" else attention, other_count=len(other))

    def current(self, letter_id: str) -> InboxRow | None:
        return next(self.rows(self.post.inbox_envelopes(letter_id=letter_id)), None)

    def open(self, letter_id: str) -> InboxLetter:
        letter = self.post.inbox_letter(letter_id)
        row = next(self.rows([letter.envelope]))
        return InboxLetter(
            row=row,
            manifest=letter.manifest,
            replies=list(self.rows(self.post.inbox_envelopes(reply_to=letter_id))),
            damaged_parts=self.post.inbox_damaged(letter),
        )


def repository_matches(path: Path | None, selected: Path | None) -> bool:
    return selected is None or (path is not None and same_path(path, selected))


def finished_matches(row: InboxRow, query: InboxRequest, now: datetime) -> bool:
    earliest = now.astimezone().date() - timedelta(days=query.days - 1)
    return (
        row.done_at is not None
        and (query.days == 3 or datetime.fromtimestamp(row.done_at, UTC).astimezone().date() >= earliest)
        and (query.guardian is None or query.guardian in (row.destination.guardian, row.taken_guardian))
        and repository_matches(row.destination.repository, query.repository)
    )
