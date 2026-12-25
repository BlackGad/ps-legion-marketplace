import sqlite3
from collections.abc import Callable

from legion.services.post._entries import FAILURE_TEXT, Entries, NewEntry
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._queue import Queue
from legion.services.post._topic_catalog import (
    Addresses,
    TopicCatalog,
)
from legion.services.post._topic_data import (
    Command,
    Entry,
    FailedEmoji,
)


class History:
    def __init__(self, index: MailIndex, catalog: TopicCatalog, queue: Queue, clock: Callable[[], float], entries: Entries) -> None:
        self.index = index
        self.catalog = catalog
        self.clock = clock
        self.entries = entries
        self.queue = queue

    def settled(self, channel: str) -> list[Entry]:
        addresses = self.catalog.addresses(channel)
        with self.index.transaction() as db:
            topics = {item.topic.id or "": item for item in self.catalog.refresh(db, addresses, channel=channel)}
            rows = db.execute(
                """SELECT * FROM entries WHERE channel = ? AND settled IS NOT NULL AND superseded IS NULL
                         AND (kind != 'command' OR NOT EXISTS (SELECT 1 FROM entries AS newer WHERE newer.channel = entries.channel
                              AND newer.topic = entries.topic AND newer.menu = entries.menu AND newer.kind = 'command' AND newer.rowid > entries.rowid))
                   ORDER BY rowid""",
                [channel],
            ).fetchall()
            return [self.entries.view(row, topics.get(row["topic"])) for row in rows]

    @staticmethod
    def counts(db: sqlite3.Connection, guardian: str) -> dict[str, int]:
        rows = db.execute(
            """SELECT outcome, count(*) AS total FROM entries
               WHERE guardian = ? AND settled IS NOT NULL AND outcome IN ('failed', 'unconfirmed') AND superseded IS NULL GROUP BY outcome""",
            [guardian],
        )
        return {row["outcome"]: row["total"] for row in rows}

    def failed_emojis(self, guardian: str, wait: float) -> list[FailedEmoji]:
        # The same entries that `counts` calls failed.
        with self.index.connection(wait=wait) as db:
            rows = db.execute(
                """SELECT entries.*, letters.letter_id FROM entries
                   LEFT JOIN letters ON letters.source_channel = entries.channel AND letters.message_id = entries.reacts_to
                   WHERE entries.guardian = ? AND entries.settled IS NOT NULL AND entries.kind = 'reaction' AND entries.outcome = 'failed'
                     AND entries.superseded IS NULL
                   ORDER BY entries.settled DESC LIMIT 5""",
                [guardian],
            )
            return [FailedEmoji(letter_id=row["letter_id"], emoji=row["emoji"], reason=self.entries.failure(row, self.entries.result(row))) for row in rows]

    def resend(self, channel: str, entry_id: str) -> None:
        addresses = self.catalog.addresses(channel)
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
        self.catalog.signal(channel)

    def _repeat_message(self, db: sqlite3.Connection, row: sqlite3.Row, addresses: Addresses) -> None:
        channel, at = row["channel"], self.clock()
        topics = {item.topic.id or "": item for item in self.catalog.refresh(db, addresses, channel=channel)}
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
        self.queue.check(db, copy, at, topics.get(row["topic"]), addresses, self.catalog.channel(db, channel))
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
        topic = self.catalog.topic(db, channel, command.topic)
        config = self.catalog.channel(db, channel)
        if config is None or not self.queue.command_allowed(config, command, topic):
            raise PostError("The channel cannot carry this command")
        if command.kind == "menu_update":
            command = command.model_copy(update={"items": config.shown_menu})
        provider_id = row["provider_id"]
        if command.kind == "topic_add" and topic is not None and topic.established:
            command = command.model_copy(update={"kind": "topic_update"})
            provider_id = topic.provider_id
        self.entries.queue_command(db, channel, command, self.clock(), provider_id=provider_id)
