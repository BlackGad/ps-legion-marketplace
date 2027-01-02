import sqlite3
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from legion.core._home import same_path
from legion.services.post._envelope import Envelope, Letter
from legion.services.post._inbox_models import (
    ATTENTION_SECONDS,
    INBOX_LIMIT,
    ExpiringLetters,
    InboxAttention,
    InboxLetter,
    InboxListing,
    InboxReason,
    InboxRequest,
    InboxRow,
    InboxSelection,
)
from legion.services.post._mail_index import MailIndex, envelope, missing_letter
from legion.services.post._mailbox import Mailbox
from legion.services.post._pack_files import PackFiles
from legion.services.post._part import Attachment
from legion.services.post._queue import Queue
from legion.services.sessions._session import activity_text


@dataclass(eq=False)
class OwnerInbox:
    _index: MailIndex
    _files: PackFiles
    _queue: Queue
    _known: Callable[[Mailbox], bool]
    _activity: Callable[[str], datetime | None]
    _clock: Callable[[], float]

    def envelopes(self, *, finished: bool = False, reply_to: str | None = None) -> list[Envelope]:
        cutoff = self._index.finished_cutoff()
        self._index.release_deleted()
        rows = self._index.inbox_rows(cutoff, finished=finished, reply_to=reply_to)
        return [envelope(row) for row in rows]

    def _row(self, letter_id: str) -> sqlite3.Row | None:
        row = self._index.lookup(letter_id, self._index.finished_cutoff())
        return self._index.current(row) if row is not None else None

    def letter(self, letter_id: str) -> Letter:
        row = self._row(letter_id)
        if row is None:
            raise missing_letter()
        return Letter(envelope=envelope(row), manifest=self._files.manifest(letter_id, row["manifest_digest"]))

    def attachment(self, letter_id: str, part_id: str) -> Attachment:
        return self.letter_attachment(letter_id, part_id)[1]

    def letter_attachment(self, letter_id: str, part_id: str) -> tuple[Letter, Attachment]:
        letter = self.letter(letter_id)
        return letter, self._files.attachment(letter_id, letter.manifest, part_id)

    def dashboard_count(self) -> int:
        return self._index.inbox_count(self._index.finished_cutoff())

    def dashboard_rows(self) -> tuple[list[InboxRow], list[str]]:
        active = list(self._rows(reversed(self.envelopes())))
        needs = [row for row in active if row.reason]
        work = [row for row in active if not row.reason]
        finished = self.envelopes(finished=True)
        cut = [key for key, size in (("needs", len(needs)), ("work", len(work)), ("done", len(finished))) if size > INBOX_LIMIT]
        rows = needs[:INBOX_LIMIT] + work[:INBOX_LIMIT] + list(self._rows(finished[:INBOX_LIMIT]))
        return rows, cut

    def ids(self) -> InboxAttention:
        ids = [row.letter_id for row in self._rows(self.envelopes()) if row.reason]
        return InboxAttention(len(ids), ids[-5:][::-1])

    def expiring(self, days: int) -> ExpiringLetters:
        return self._index.inbox_expiring(self._index.finished_cutoff(), self._index.finished_cutoff(days))

    def change(self, selection: InboxSelection, action: Literal["give", "put_back", "delete"], guardian: str | None = None) -> bool:
        if action == "delete":
            return self._inbox_delete(selection=selection)
        return self.move(selection, Mailbox(guardian=guardian) if action == "give" else None) is not None

    def move(self, selection: InboxSelection, destination: Mailbox | None) -> str | None:
        return self._index.inbox_move(selection, destination, self._clock())

    def delete_finished(self, oldest: float, read_at: float) -> bool:
        return self._inbox_delete(oldest=oldest, read_at=read_at)

    def _inbox_delete(self, *, selection: InboxSelection | None = None, oldest: float = 0, read_at: float = 0) -> bool:
        ids = self._index.inbox_delete(self._index.finished_cutoff(), selection=selection, oldest=oldest, read_at=read_at)
        self._files.release(ids)
        return bool(ids)

    def _rows(self, envelopes: Iterable[Envelope]) -> Iterator[InboxRow]:
        now = datetime.fromtimestamp(self._clock(), UTC)
        known: dict[str, bool] = {}
        for letter in envelopes:
            attention = None
            if letter.state != "done":
                waiting_since = letter.saved_at if letter.waiting_since is None else letter.waiting_since
                destination = letter.destination
                key = destination.key
                if key and key not in known:
                    known[key] = self._known(destination)
                if not key:
                    attention = InboxReason(kind="choose", detail="")
                elif not known[key]:
                    detail = destination.guardian or (destination.repository.name if destination.repository else "")
                    attention = InboxReason(kind="deleted", detail=detail)
                elif letter.taken_at is not None and now.timestamp() - letter.taken_at >= ATTENTION_SECONDS:
                    activity = self._activity(letter.taken_session or "")
                    detail = f"last {activity_text(activity, now)}" if activity else "last activity unavailable"
                    attention = InboxReason(kind="taken", detail=detail)
                elif letter.state == "new" and now.timestamp() - waiting_since >= ATTENTION_SECONDS:
                    detail = activity_text(datetime.fromtimestamp(waiting_since, UTC), now).removeprefix("active ")
                    attention = InboxReason(kind="waiting", detail=detail)
            reason = attention.text(str(letter.taken_guardian) if attention.kind == "taken" else "") if attention else ""
            yield InboxRow.model_validate(letter.model_dump() | {"reason": reason, "attention": attention, "revision": letter.revision})

    def list(self, query: InboxRequest, *, owner: bool = True) -> InboxListing:
        read_at = self._clock()
        finished = query.action == "finished"
        envelopes = self.envelopes(finished=finished)
        other_count = finished_bytes = 0
        keep_days = self._index.finished_days()
        if finished:
            envelopes = [letter for letter in envelopes if letter.done_at is not None and letter.done_at <= read_at]
            now = datetime.fromtimestamp(read_at, UTC)
            selected = [row for row in self._rows(envelopes) if finished_matches(row, query, now, keep_days)]
            if owner:
                finished_bytes = sum(letter.size for letter in envelopes)
        else:
            rows = list(self._rows(envelopes))
            selected = [row for row in rows if row.reason]
            other_count = len(rows) - len(selected)
            if query.action == "all":
                selected.extend(row for row in rows if not row.reason)
        owner_list = owner and query.action == "list"
        return InboxListing(
            letters=selected if owner else selected[:INBOX_LIMIT],
            total=len(selected),
            other_count=other_count,
            finished_bytes=finished_bytes,
            keep_days=keep_days,
            read_at=read_at if owner else None,
            outgoing_count=self._queue.waiting_count(read_at) if owner_list else 0,
        )

    def envelope(self, letter_id: str) -> Envelope | None:
        row = self._row(letter_id)
        return envelope(row) if row is not None else None

    def current(self, letter_id: str) -> InboxRow | None:
        letter = self.envelope(letter_id)
        return next(self._rows([letter])) if letter is not None else None

    def open(self, letter_id: str) -> InboxLetter:
        letter = self.letter(letter_id)
        row = next(self._rows([letter.envelope]))
        return InboxLetter(
            row=row,
            manifest=letter.manifest,
            replies=list(self._rows(self.envelopes(reply_to=letter_id))),
            what_comes_in=letter.envelope.what_comes_in,
        )


def finished_matches(row: InboxRow, query: InboxRequest, now: datetime, keep_days: int | None) -> bool:
    # The kept time counts in hours and can touch one date more, so asking for all of it filters nothing.
    # With one day kept, 1 asks for today.
    days = None if query.days is None or (keep_days is not None and query.days >= max(keep_days, 2)) else query.days
    repository = row.destination.repository
    return (
        row.done_at is not None
        and (days is None or datetime.fromtimestamp(row.done_at, UTC).astimezone().date() >= now.astimezone().date() - timedelta(days=days - 1))
        and (query.guardian is None or query.guardian in (row.destination.guardian, row.taken_guardian))
        and (query.repository is None or (repository is not None and same_path(repository, query.repository)))
    )
