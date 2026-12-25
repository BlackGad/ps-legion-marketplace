import sqlite3
from collections.abc import Callable
from typing import Literal

from legion.services.post._attachment import Attachment
from legion.services.post._envelope import Envelope
from legion.services.post._error import PostError
from legion.services.post._inbox_models import (
    ATTENTION_SECONDS,
    ExpiringLetters,
    InboxAttention,
    InboxSelection,
)
from legion.services.post._letter import Letter
from legion.services.post._letters import missing_letter
from legion.services.post._mail_index import MailIndex, envelope
from legion.services.post._mailbox import Mailbox
from legion.services.post._pack_files import PackFiles


class OwnerInbox:
    def __init__(
        self, index: MailIndex, files: PackFiles, session_exists: Callable[[str], bool], clock: Callable[[], float], finished_days: Callable[[], int | None], finished_cutoff: Callable[[], float]
    ) -> None:
        self._index = index
        self._files = files
        self._session_exists = session_exists
        self._clock = clock
        self.finished_days = finished_days
        self._finished_cutoff = finished_cutoff

    def envelopes(self, *, finished: bool = False, reply_to: str | None = None, letter_id: str | None = None) -> list[Envelope]:
        cutoff = self._finished_cutoff()
        if letter_id is None:
            rows = self._index.inbox.rows(cutoff, finished=finished, reply_to=reply_to)
            if self._index.release_deleted(rows):
                rows = self._index.inbox.rows(cutoff, finished=finished, reply_to=reply_to)
            return [envelope(row) for row in rows]
        row = self._inbox_row(letter_id, cutoff)
        current = self._index.current(row) if row is not None else None
        return [envelope(current)] if current is not None else []

    def _inbox_row(self, letter_id: str, cutoff: float) -> sqlite3.Row | None:
        row = self._index.lookup(letter_id)
        return row if row is not None and (row["done_at"] is None or row["done_at"] > cutoff) else None

    def letter(self, letter_id: str) -> Letter:
        row = self._inbox_row(letter_id, self._finished_cutoff())
        if row is None or (row := self._index.current(row)) is None:
            raise missing_letter()
        return Letter(envelope=envelope(row), manifest=self._files.manifest(letter_id, row["manifest_digest"]))

    def attachment(self, letter_id: str, part_id: str) -> Attachment:
        return self._files.attachment(letter_id, self.letter(letter_id).manifest, part_id)

    def ids(self, known: Callable[[Mailbox], bool]) -> InboxAttention:
        before = self._clock() - ATTENTION_SECONDS
        destinations: dict[str, bool] = {}
        sessions: dict[str, bool] = {}
        ids: list[str] = []
        count = 0
        for row in self._index.inbox.attention():
            key = row["destination_key"]
            if key not in destinations:
                destinations[key] = bool(key) and known(Mailbox.model_validate_json(row["destination"]))
            needs_owner = not destinations[key] or (row["taken_at"] is not None and row["taken_at"] <= before)
            if not needs_owner and row["waiting_since"] <= before:
                session = row["taken_session"]
                if session and session not in sessions:
                    sessions[session] = self._session_exists(session)
                needs_owner = not session or not sessions[session]
            if needs_owner:
                count += 1
                if len(ids) < 5:
                    ids.append(row["letter_id"])
        return InboxAttention(count, ids)

    def expiring(self, days: int) -> ExpiringLetters:
        return self._index.inbox.expiring(self._finished_cutoff(), self._clock() - days * 86400)

    def change(self, selection: InboxSelection, action: Literal["give", "put_back", "delete"], guardian: str | None = None) -> bool:
        if action == "delete":
            return self._inbox_delete(selection=selection)
        if action == "give" and guardian is None:
            raise PostError("Choose a Guardian")
        return self._index.inbox.move(selection, Mailbox(guardian=guardian) if action == "give" else None, self._clock())

    def delete_finished(self, oldest: float, read_at: float) -> bool:
        return self._inbox_delete(oldest=oldest, read_at=read_at)

    def _inbox_delete(self, *, selection: InboxSelection | None = None, oldest: float = 0, read_at: float = 0) -> bool:
        ids = self._index.inbox.delete(self._finished_cutoff(), selection=selection, oldest=oldest, read_at=read_at)
        for letter_id in ids:
            self._files.release(letter_id)
        return bool(ids)
