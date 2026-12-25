import json
import sqlite3
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from legion.services.post._topic_data import Command, Entry, Result, SavedTopic

FAILURE_TEXT = {
    "expired": "Delivery time expired",
    "command_unsupported": "The channel cannot carry this command",
    "topic_stopped": "The topic stopped",
    "topic_changed": "The topic changed",
    "message_unsupported": "The channel cannot carry this message",
    "interrupted": "The connection ended during delivery",
    "pairing_changed": "The pairing changed",
    "discarded": "The owner deleted it from the Inbox",
    "replaced": "Replaced by a newer one",
    "resent": "Sent again",
    "unavailable": "The channel is unavailable",
    "unsupported": "The channel does not support this entry",
    "too_large": "The entry exceeds the channel's size limit",
    "rejected": "The channel rejected the entry",
}

type EntryKind = Literal["message", "reply", "test", "answer", "reaction", "command"]


@dataclass(frozen=True, kw_only=True)
class NewEntry:
    kind: EntryKind
    channel: str
    topic: str
    at: float
    pack: str | None = None
    guardian: str | None = None
    session: str | None = None
    repository: str | None = None
    purpose: str | None = None
    text_id: str | None = None
    message_id: str | None = None
    epoch: str | None = None
    needs_text: bool = False
    needs_files: bool = False
    command: Command | None = None
    emoji: str | None = None
    reacts_to: str | None = None
    provider_id: str | None = None


class Entries:
    def insert(self, db: sqlite3.Connection, entry: NewEntry) -> str:
        entry_id = uuid4().hex
        db.execute(
            """INSERT INTO entries(id, kind, channel, topic, pack, guardian, session, repository, purpose,
                   text_id, message_id, epoch, needs_text, needs_files, command, emoji, reacts_to, provider_id, created, due)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                entry_id,
                entry.kind,
                entry.channel,
                entry.topic,
                entry.pack,
                entry.guardian,
                entry.session,
                entry.repository,
                entry.purpose,
                entry.text_id,
                entry.message_id,
                entry.epoch,
                entry.needs_text,
                entry.needs_files,
                entry.command.model_dump_json() if entry.command is not None else None,
                entry.emoji,
                entry.reacts_to,
                entry.provider_id,
                entry.at,
                entry.at,
            ],
        )
        return entry_id

    def queue_command(self, db: sqlite3.Connection, channel: str, command: Command, at: float, *, provider_id: str | None = None) -> None:
        # A newer command replaces a waiting one about the same topic, mode or menu.
        topic = command.topic or ""
        db.execute(
            """UPDATE entries SET settled = ?, superseded = 'replaced', outcome = 'failed'
               WHERE channel = ? AND topic = ? AND menu = ? AND kind = 'command' AND settled IS NULL""",
            [at, channel, topic, command.kind == "menu_update"],
        )
        self.insert(db, NewEntry(kind="command", channel=channel, topic=topic, command=command, provider_id=provider_id, at=at))

    @staticmethod
    def fail(db: sqlite3.Connection, entry_id: str, now: float, code: str) -> None:
        # What the program already took may have arrived, so it is not called failed.
        db.execute(
            """UPDATE entries SET settled = ?, outcome = CASE WHEN handed THEN 'unconfirmed' ELSE 'failed' END,
                   result_data = NULL, failure_code = ? WHERE id = ? AND settled IS NULL""",
            [now, code, entry_id],
        )

    @staticmethod
    def result(row: sqlite3.Row) -> Result | None:
        if row["outcome"] == "pending":
            return None
        details = json.loads(row["result_data"]) if row["result_data"] is not None else {}
        return Result(status=row["outcome"], **{key: value for key, value in details.items() if key in Result.model_fields})

    @staticmethod
    def failure(row: sqlite3.Row, result: Result | None) -> str | None:
        code = row["superseded"] or row["failure_code"]
        if code is None and row["settled"] is not None and result is not None:
            code = result.reason
        return FAILURE_TEXT.get(code) if code is not None else None

    @classmethod
    def view(cls, row: sqlite3.Row, topic: SavedTopic | None) -> Entry:
        kind = row["kind"] if row["kind"] in {"command", "reaction"} else "message"
        command = Command.model_validate_json(row["command"]) if kind == "command" else None
        result = cls.result(row)
        return Entry(
            id=row["id"],
            topic=row["topic"] or None,
            kind=kind,
            message=row["reacts_to"],
            emoji=row["emoji"],
            provider_topic=row["provider_id"] if command is not None else topic.provider_id if topic is not None else None,
            command=command,
            sender_session=row["session"],
            result=result,
            failure=cls.failure(row, result),
            at=row["settled"],
        )
