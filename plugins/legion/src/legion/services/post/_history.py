import sqlite3
from collections.abc import Callable
from contextlib import suppress
from typing import TypedDict

from legion.services.post._entries import Entries, NewEntry
from legion.services.post._entry_view import (
    FAILURE_TEXT,
    failure,
    read_result,
    view,
)
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, read_channel
from legion.services.post._pack_files import PackFiles
from legion.services.post._queue import Queue
from legion.services.post._saved_topic import Addresses
from legion.services.post._topic_data import (
    Command,
    Entry,
    FailedMessage,
)
from legion.services.post._topics import Topics

_SETTLED = "FROM entries WHERE guardian = ? AND settled IS NOT NULL AND superseded IS NULL"
_RECEIPT_COUNTS = f"""SELECT count(*) FILTER (WHERE outcome = 'failed') AS failed,
                             count(*) FILTER (WHERE outcome = 'unconfirmed') AS unconfirmed
                      {_SETTLED} AND outcome IN ('failed', 'unconfirmed')"""


class ReceiptCounts(TypedDict):
    failed: int
    unconfirmed: int


class History:
    def __init__(self, index: MailIndex, topics: Topics, queue: Queue, clock: Callable[[], float], entries: Entries, files: PackFiles) -> None:
        self.index = index
        self.topics = topics
        self.clock = clock
        self.entries = entries
        self.queue = queue
        self.files = files

    def settled(self, channel: str) -> list[Entry]:
        addresses = self.topics.addresses(channel)
        with self.index.transaction() as db:
            topics = {item.topic.id or "": item for item in self.topics.refresh(db, addresses, channel=channel)}
            rows = db.execute(
                """SELECT * FROM entries WHERE channel = ? AND settled IS NOT NULL AND superseded IS NULL
                         AND (kind != 'command' OR NOT EXISTS (SELECT 1 FROM entries AS newer WHERE newer.channel = entries.channel
                              AND newer.topic = entries.topic AND newer.menu = entries.menu AND newer.kind = 'command' AND newer.rowid > entries.rowid))
                   ORDER BY rowid""",
                [channel],
            ).fetchall()
            return [view(row, topics.get(row["topic"])) for row in rows]

    @staticmethod
    def counts(db: sqlite3.Connection, guardian: str) -> ReceiptCounts:
        row = db.execute(_RECEIPT_COUNTS, [guardian]).fetchone()
        return {"failed": row["failed"], "unconfirmed": row["unconfirmed"]}

    @staticmethod
    def recent(db: sqlite3.Connection, guardian: str) -> list[sqlite3.Row]:
        return db.execute(
            f"""WITH counts AS ({_RECEIPT_COUNTS}), recent AS (
                   SELECT rowid, * {_SETTLED} AND outcome = 'failed'
                   ORDER BY settled DESC, rowid DESC LIMIT 5
               )
               SELECT counts.*, recent.*, outgoing_packs.digest,
                      (SELECT letter_id FROM letters WHERE recent.reacts_to IS NOT NULL AND source_channel = recent.channel AND message_id = recent.reacts_to
                       ORDER BY sequence DESC LIMIT 1) AS letter_id
               FROM counts LEFT JOIN recent ON TRUE LEFT JOIN outgoing_packs ON outgoing_packs.id = recent.pack
               ORDER BY recent.settled DESC, recent.rowid DESC""",  # noqa: S608 - Only fixed SQL clauses are interpolated.
            [guardian, guardian],
        ).fetchall()

    def failures(self, rows: list[sqlite3.Row]) -> list[FailedMessage]:
        failures = []
        for row in rows:
            preview = "(message unavailable)"
            if row["kind"] == "reaction":
                letter = f"letter {row['letter_id']}" if row["letter_id"] else "a letter that is gone"
                preview = f"Emoji {row['emoji']} on {letter}"
            elif row["digest"] is not None:
                with suppress(PostError):
                    preview = self.files.manifest(row["pack"], row["digest"]).first_line
            failures.append(FailedMessage(channel=row["channel"], preview=preview, reason=failure(row, read_result(row))))
        return failures

    def resend(self, channel: str, entry_id: str) -> None:
        addresses = self.topics.addresses(channel)
        with self.index.transaction() as db:
            row = db.execute(
                """SELECT rowid, * FROM entries WHERE id = ? AND channel = ? AND outcome = 'failed'
                   AND superseded IS NULL AND kind != 'reaction'""",
                [entry_id, channel],
            ).fetchone()
            if row is None:
                raise PostError("Only a failed message or change can be sent again", code="conflict")
            if row["kind"] != "command":
                self._repeat_message(db, row, addresses)
            else:
                self._repeat_command(db, row)
        self.entries.signal(channel)

    def _repeat_message(self, db: sqlite3.Connection, row: sqlite3.Row, addresses: Addresses) -> None:
        channel, at = row["channel"], self.clock()
        topics = {item.topic.id or "": item for item in self.topics.refresh(db, addresses, channel=channel)}
        # A new entry ID, so a program does not take the message for the one that failed.
        entry_id = self.entries.insert(
            db,
            NewEntry(
                kind=row["kind"],
                channel=channel,
                topic=row["topic"],
                pack=row["pack"],
                guardian=row["guardian"],
                session=row["session"],
                repository=row["repository"],
                purpose=row["purpose"],
                text_id=row["text_id"],
                message_id=row["message_id"],
                epoch=row["epoch"],
                needs_text=bool(row["needs_text"]),
                needs_files=bool(row["needs_files"]),
                at=at,
            ),
        )
        copy = db.execute("SELECT * FROM entries WHERE id = ?", [entry_id]).fetchone()
        self.queue.check(db, copy, at, topics.get(row["topic"]), addresses, read_channel(db, channel))
        refused = db.execute("SELECT failure_code FROM entries WHERE id = ?", [entry_id]).fetchone()["failure_code"]
        if refused is not None:
            raise PostError(f"Not sent. {FAILURE_TEXT[refused]}", code="conflict")
        db.execute("UPDATE entries SET superseded = 'resent' WHERE id = ?", [row["id"]])

    def _repeat_command(self, db: sqlite3.Connection, row: sqlite3.Row) -> None:
        channel = row["channel"]
        if db.execute(
            "SELECT 1 FROM entries WHERE channel = ? AND topic = ? AND menu = ? AND kind = 'command' AND rowid > ?",
            [channel, row["topic"], row["menu"], row["rowid"]],
        ).fetchone():
            raise PostError("Choose the latest failed command", code="conflict")
        command = Command.model_validate_json(row["command"])
        topic = self.topics.topic(db, channel, command.topic)
        config = read_channel(db, channel)
        if config is None or not self.queue.command_allowed(config, command, topic):
            raise PostError("The channel cannot carry this command")
        if command.kind == "menu_update":
            command = command.model_copy(update={"items": config.shown_menu})
        provider_id = row["provider_id"]
        if command.kind == "topic_add" and topic is not None and topic.established:
            command = command.model_copy(update={"kind": "topic_update"})
            provider_id = topic.provider_id
        self.entries.queue_command(db, channel, command, self.clock(), provider_id=provider_id)
