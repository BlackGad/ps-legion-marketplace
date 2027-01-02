import json
import sqlite3
from collections.abc import Callable
from hashlib import sha256
from typing import Literal

from legion.services.post._error import PostError

# How long Post recognises a repeat, tries to send, keeps results of sending and keeps receipts.
RECEIPT_SECONDS = 3 * 24 * 60 * 60
PLANNED_SOURCE = ":planned"  # Outside the set of Guardian names.

type ReceiptKind = Literal["letter", "topic", "channel"]

# A receipt keeps enough to answer a repeat without storing the message text.
# Topic receipts also keep topic names.
RECEIPTS_SCHEMA = (
    """CREATE TABLE receipts (
        kind TEXT NOT NULL CHECK(kind IN ('letter', 'topic', 'channel')),
        source TEXT NOT NULL, message_id TEXT NOT NULL, answer TEXT NOT NULL,
        fingerprint TEXT NOT NULL, saved_at REAL NOT NULL, PRIMARY KEY (kind, source, message_id)
    )""",
    "CREATE INDEX receipt_age ON receipts(saved_at)",
)


def fingerprint(*values: str | None) -> str:
    return sha256(json.dumps(values).encode()).hexdigest()


class Receipts:
    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock

    def find(self, db: sqlite3.Connection, kind: ReceiptKind, source: str, message_id: str, *, cutoff: float | None = None) -> sqlite3.Row | None:
        return db.execute(
            "SELECT fingerprint, answer FROM receipts WHERE kind = ? AND source = ? AND message_id = ? AND saved_at > ?",
            [kind, source, message_id, self.clock() - RECEIPT_SECONDS if cutoff is None else cutoff],
        ).fetchone()

    @staticmethod
    def check(kind: ReceiptKind, receipt: sqlite3.Row, content: str) -> str:
        if receipt["fingerprint"] != content:
            noun = "message" if kind == "topic" else "letter"
            raise PostError(f"This message ID already names a different {noun}", code="conflict")
        return receipt["answer"]

    def save(self, db: sqlite3.Connection, kind: ReceiptKind, source: str, message_id: str, content: str, answer: str, *, at: float | None = None) -> None:
        db.execute(
            """INSERT INTO receipts(kind, source, message_id, answer, fingerprint, saved_at) VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(kind, source, message_id) DO UPDATE
               SET answer = excluded.answer, fingerprint = excluded.fingerprint, saved_at = excluded.saved_at""",
            [kind, source, message_id, answer, content, self.clock() if at is None else at],
        )

    @staticmethod
    def count_since(db: sqlite3.Connection, kind: ReceiptKind, source: str, since: float) -> int:
        return db.execute("SELECT count(*) FROM receipts WHERE kind = ? AND source = ? AND saved_at > ?", [kind, source, since]).fetchone()[0]

    @staticmethod
    def pending_plans(db: sqlite3.Connection, plans: set[str] | None) -> bool:
        if not plans or not db.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'receipts'").fetchone():
            return False
        return (
            db.execute(
                "SELECT 1 FROM receipts WHERE kind = 'letter' AND source = ? AND message_id IN (SELECT value FROM json_each(?)) LIMIT 1",
                [PLANNED_SOURCE, json.dumps(sorted(plans))],
            ).fetchone()
            is not None
        )

    def prune(self, db: sqlite3.Connection, limit: int, plans: set[str] | None) -> None:
        # If we cannot list the planned store, preserve its receipts.
        live = None if plans is None else json.dumps(sorted(plans))
        db.execute(
            """DELETE FROM receipts WHERE rowid IN (
                   SELECT rowid FROM receipts WHERE saved_at <= ?
                   AND NOT (kind = 'letter' AND source = ? AND (? IS NULL OR message_id IN (SELECT value FROM json_each(?))))
                   LIMIT ?
               )""",
            [self.clock() - RECEIPT_SECONDS, PLANNED_SOURCE, live, live, limit],
        )
