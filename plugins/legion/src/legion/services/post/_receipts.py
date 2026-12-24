import json
import sqlite3
from collections.abc import Callable
from hashlib import sha256

from legion.services.post._error import PostError

# How long Post recognises a repeat, tries to send, keeps results of sending and keeps receipts.
RECEIPT_SECONDS = 3 * 24 * 60 * 60

# What stays of an accepted message: enough to answer a repeat, without its text or names.
RECEIPTS_SCHEMA = (
    """CREATE TABLE receipts (
        source TEXT NOT NULL, message_id TEXT NOT NULL, letter_id TEXT, status TEXT NOT NULL,
        fingerprint TEXT NOT NULL, saved_at REAL NOT NULL, PRIMARY KEY (source, message_id)
    )""",
    "CREATE INDEX receipt_age ON receipts(saved_at)",
)


def fingerprint(*values: str | None) -> str:
    return sha256(json.dumps(values).encode()).hexdigest()


class Receipts:
    def __init__(self, clock: Callable[[], float]) -> None:
        self.clock = clock

    def find(self, db: sqlite3.Connection, source: str, message_id: str) -> sqlite3.Row | None:
        return db.execute(
            "SELECT * FROM receipts WHERE source = ? AND message_id = ? AND saved_at > ?",
            [source, message_id, self.clock() - RECEIPT_SECONDS],
        ).fetchone()

    @staticmethod
    def check(receipt: sqlite3.Row, content: str) -> sqlite3.Row:
        if receipt["fingerprint"] != content:
            raise PostError("This message ID already names a different letter", code="conflict")
        return receipt

    def save(self, db: sqlite3.Connection, source: str, message_id: str, content: str, *, status: str, letter_id: str | None) -> None:
        db.execute("INSERT OR REPLACE INTO receipts VALUES (?, ?, ?, ?, ?, ?)", [source, message_id, letter_id, status, content, self.clock()])

    @staticmethod
    def count_since(db: sqlite3.Connection, source: str, since: float) -> int:
        return db.execute("SELECT count(*) FROM receipts WHERE source = ? AND saved_at > ?", [source, since]).fetchone()[0]

    def prune(self, db: sqlite3.Connection, limit: int) -> None:
        db.execute(
            "DELETE FROM receipts WHERE rowid IN (SELECT rowid FROM receipts WHERE saved_at <= ? LIMIT ?)",
            [self.clock() - RECEIPT_SECONDS, limit],
        )
