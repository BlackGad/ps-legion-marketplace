import json
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, closing

from legion.services.post._inbox_models import ExpiringLetters, InboxSelection
from legion.services.post._mailbox import Mailbox

RESET_LETTER = """UPDATE letters SET state = 'new', taken_guardian = NULL, taken_session = NULL,
    taken_conversation = NULL, taken_at = NULL"""
_MATCH_REVISION = "letter_id = :id AND inbox_revision(state, taken_at, destination_key) = :revision"

INBOX_SCHEMA = (
    """CREATE TABLE inbox_deleted (
        source TEXT NOT NULL, message_id TEXT NOT NULL, letter_id TEXT NOT NULL, done_at REAL NOT NULL,
        PRIMARY KEY (source, message_id)
    )""",
    "CREATE INDEX inbox_deleted_days ON inbox_deleted(done_at)",
)


def deleted_receipt(db: sqlite3.Connection, source: str, message_id: str, cutoff: float) -> str | None:
    row = db.execute("SELECT letter_id FROM inbox_deleted WHERE source = ? AND message_id = ? AND done_at > ?", [source, message_id, cutoff]).fetchone()
    return row["letter_id"] if row else None


class InboxIndex:
    def __init__(self, connection: Callable[[], AbstractContextManager[sqlite3.Connection]]) -> None:
        self.connection = connection

    def deleted(self, source: str, message_id: str, cutoff: float) -> str | None:
        with self.connection() as db:
            return deleted_receipt(db, source, message_id, cutoff)

    def rows(self, cutoff: float, *, finished: bool, reply_to: str | None) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """SELECT * FROM letters WHERE state <> 'expired' AND (done_at IS NULL OR done_at > :cutoff)
                   AND ((:reply IS NOT NULL AND reply_to = :reply)
                     OR (:reply IS NULL AND (state = 'done') = :finished))
                   ORDER BY CASE WHEN state = 'done' THEN -done_at ELSE sequence END""",
                {"cutoff": cutoff, "finished": finished, "reply": reply_to},
            ).fetchall()

    def attention(self) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """SELECT letter_id, destination, destination_key, state, taken_session, taken_at,
                          COALESCE(waiting_since, saved_at) AS waiting_since
                   FROM letters WHERE state IN ('new', 'taken') ORDER BY sequence DESC"""
            ).fetchall()

    def expiring(self, cutoff: float, new_cutoff: float) -> ExpiringLetters:
        with self.connection() as db:
            row = db.execute(
                "SELECT count(*) AS count, COALESCE(sum(size), 0) AS size FROM letters WHERE state = 'done' AND done_at > ? AND done_at <= ?",
                [cutoff, new_cutoff],
            ).fetchone()
        return ExpiringLetters(count=row["count"], size=row["size"])

    def move(self, selection: InboxSelection, destination: Mailbox | None, at: float) -> bool:
        params = {"id": selection.letter_id, "revision": selection.revision, "at": at}
        with self.connection() as db:
            if destination is None:
                return bool(db.execute(f"{RESET_LETTER}, waiting_since = :at WHERE {_MATCH_REVISION} AND state = 'taken'", params).rowcount)
            params |= {"guardian": destination.guardian or "", "key": destination.key}
            return bool(
                db.execute(
                    f"""{RESET_LETTER}, waiting_since = :at, original_destination = COALESCE(original_destination, destination),
                   original_reply = CASE WHEN original_destination IS NULL THEN reply_to ELSE original_reply END,
                   destination = json_set(destination, '$.guardian', :guardian), destination_key = :key,
                   reply_to = NULL, reply_session = NULL, authority = 'information'
                   WHERE {_MATCH_REVISION} AND state IN ('new', 'taken') AND destination_key <> :key""",
                    params,
                ).rowcount
            )

    def delete(self, at: float, cutoff: float, *, selection: InboxSelection | None = None, read_at: float = 0) -> list[str]:
        with self.connection() as db:
            with closing(
                db.execute(
                    """DELETE FROM letters
                    WHERE ((:id IS NULL AND state = 'done' AND done_at <= :read_at)
                        OR (letter_id = :id AND inbox_revision(state, taken_at, destination_key) = :revision))
                    AND state <> 'expired' AND (done_at IS NULL OR done_at > :cutoff)
                    RETURNING letter_id, source, source_channel, message_id, state, done_at""",
                    {"id": selection.letter_id if selection else None, "revision": selection.revision if selection else None, "cutoff": cutoff, "read_at": read_at},
                )
            ) as cursor:
                rows = cursor.fetchall()
            self._leave_receipts(db, rows, deleted_at=at)
        return [row["letter_id"] for row in rows]

    def expire(self, cutoff: float, receipts_cutoff: float, limit: int) -> list[str]:
        with self.connection() as db:
            # Look first, so a call with nothing to delete does not wait to write.
            if db.execute("SELECT 1 FROM inbox_deleted WHERE done_at <= ? LIMIT 1", [receipts_cutoff]).fetchone():
                db.execute("DELETE FROM inbox_deleted WHERE done_at <= ?", [receipts_cutoff])
            over = [row["letter_id"] for row in db.execute("SELECT letter_id FROM letters WHERE done_at <= ? ORDER BY done_at LIMIT ?", [cutoff, limit])]
            if not over:
                return []
            with closing(
                db.execute(
                    """DELETE FROM letters WHERE letter_id IN (SELECT value FROM json_each(?)) AND done_at <= ?
                    RETURNING letter_id, source, source_channel, message_id, state, done_at""",
                    [json.dumps(over), cutoff],
                )
            ) as cursor:
                rows = cursor.fetchall()
            self._leave_receipts(db, rows)
        return [row["letter_id"] for row in rows]

    # What stays of a deleted letter, to recognise a repeat. A topic receipt counts from the deletion, or from the finish when the time is over.
    @staticmethod
    def _leave_receipts(db: sqlite3.Connection, rows: list[sqlite3.Row], *, deleted_at: float | None = None) -> None:
        db.executemany(
            "INSERT OR REPLACE INTO inbox_deleted VALUES (?, ?, ?, ?)",
            ([row["source"], row["message_id"], row["letter_id"], row["done_at"] or deleted_at] for row in rows if row["source_channel"] is None and row["state"] != "expired"),
        )
        db.executemany(
            "UPDATE outside_receipts SET saved_at = ? WHERE channel = ? AND message_id = ?",
            ([deleted_at or row["done_at"], row["source_channel"], row["message_id"]] for row in rows if row["source_channel"] is not None),
        )
