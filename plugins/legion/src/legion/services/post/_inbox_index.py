import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, closing

from legion.services.post._inbox_models import InboxSelection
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
            db.execute("PRAGMA secure_delete = ON")
            with closing(
                db.execute(
                    """UPDATE letters SET state = 'expired'
                    WHERE ((:id IS NULL AND state = 'done' AND done_at <= :read_at)
                        OR (letter_id = :id AND inbox_revision(state, taken_at, destination_key) = :revision))
                    AND state <> 'expired' AND (done_at IS NULL OR done_at > :cutoff)
                    RETURNING letter_id, source, source_channel, message_id, done_at""",
                    {"id": selection.letter_id if selection else None, "revision": selection.revision if selection else None, "cutoff": cutoff, "read_at": read_at},
                )
            ) as cursor:
                rows = cursor.fetchall()
            db.executemany(
                "INSERT OR REPLACE INTO inbox_deleted VALUES (?, ?, ?, ?)",
                ([row["source"], row["message_id"], row["letter_id"], row["done_at"] or at] for row in rows if row["source_channel"] is None),
            )
            db.executemany(
                "UPDATE outside_receipts SET saved_at = ? WHERE channel = ? AND message_id = ?",
                ([at, row["source_channel"], row["message_id"]] for row in rows if row["source_channel"] is not None),
            )
            ids = [row["letter_id"] for row in rows]
            db.executemany(
                """UPDATE letters SET source = '', source_session = '', source_name = NULL, topic_name = NULL, source_channel = NULL,
                   source_topic = NULL, source_epoch = NULL, what_comes_in = NULL, authority = 'information', answer_missing = 0,
                   destination = '{}', destination_key = '', original_destination = NULL, original_reply = NULL, waiting_since = NULL,
                   message_id = '', reply_to = NULL, reply_session = NULL, first_line = '', manifest_digest = '', size = 0,
                   taken_guardian = NULL, taken_session = NULL, taken_conversation = NULL, taken_at = NULL, done_at = 0, note = NULL
                   WHERE letter_id = ?""",
                ([letter_id] for letter_id in ids),
            )
        return ids
