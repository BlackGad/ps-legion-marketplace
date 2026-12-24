import sqlite3
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager, closing

from legion.services.post._inbox_models import InboxSelection
from legion.services.post._mailbox import Mailbox

RESET_LETTER = """UPDATE letters SET state = 'new', taken_guardian = NULL, taken_session = NULL,
    taken_conversation = NULL, taken_at = NULL"""
_MATCH_REVISION = """letter_id = :id AND COALESCE(
    (SELECT revision FROM inbox_edits WHERE letter_id = :id), 0) = :revision"""


def install_inbox_index(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS inbox_edits (
        letter_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, original_destination TEXT NOT NULL, original_reply TEXT, waiting_since REAL
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS inbox_deleted (
        source TEXT NOT NULL, message_id TEXT NOT NULL, letter_id TEXT NOT NULL, done_at REAL NOT NULL,
        PRIMARY KEY (source, message_id)
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS inbox_deleted_days ON inbox_deleted(done_at)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS inbox_revise AFTER UPDATE ON letters
        WHEN OLD.state <> NEW.state OR OLD.destination <> NEW.destination BEGIN
        INSERT INTO inbox_edits (letter_id, revision, original_destination, original_reply)
        VALUES (OLD.letter_id, 1, OLD.destination, OLD.reply_to)
        ON CONFLICT(letter_id) DO UPDATE SET revision = revision + 1;
    END""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS inbox_forget AFTER DELETE ON letters BEGIN
        DELETE FROM inbox_edits WHERE letter_id = OLD.letter_id;
    END""")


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
                """SELECT letters.*, COALESCE(inbox_edits.revision, 0) AS revision, inbox_edits.waiting_since
                   FROM letters LEFT JOIN inbox_edits USING (letter_id)
                   WHERE state <> 'expired' AND (done_at IS NULL OR done_at > :cutoff)
                   AND ((:reply IS NOT NULL AND reply_to = :reply)
                     OR (:reply IS NULL AND (state = 'done') = :finished))
                   ORDER BY CASE WHEN state = 'done' THEN -done_at ELSE sequence END""",
                {"cutoff": cutoff, "finished": finished, "reply": reply_to},
            ).fetchall()

    def row(self, letter_id: str, cutoff: float) -> sqlite3.Row | None:
        with self.connection() as db:
            return db.execute(
                """SELECT letters.*, COALESCE(inbox_edits.revision, 0) AS revision, inbox_edits.waiting_since
                   FROM letters LEFT JOIN inbox_edits USING (letter_id)
                   WHERE letter_id = ? AND state <> 'expired' AND (done_at IS NULL OR done_at > ?)""",
                [letter_id, cutoff],
            ).fetchone()

    def move(self, selection: InboxSelection, destination: Mailbox | None, at: float) -> bool:
        params = {"id": selection.letter_id, "revision": selection.revision}
        with self.connection() as db:
            if destination is None:
                changed = db.execute(f"{RESET_LETTER} WHERE {_MATCH_REVISION} AND state = 'taken'", params).rowcount
            else:
                params |= {"guardian": destination.guardian or "", "key": destination.key}
                changed = db.execute(
                    f"""{RESET_LETTER}, destination = json_set(destination, '$.guardian', :guardian), destination_key = :key,
                       reply_to = NULL, reply_session = NULL
                       WHERE {_MATCH_REVISION} AND state IN ('new', 'taken') AND destination_key <> :key""",
                    params,
                ).rowcount
            if changed:
                db.execute("UPDATE inbox_edits SET waiting_since = ? WHERE letter_id = ?", [at, selection.letter_id])
            return bool(changed)

    def delete(self, selections: Sequence[InboxSelection], at: float, cutoff: float, *, finished: bool = False) -> bool:
        with self.connection() as db:
            for selection in selections:
                with closing(
                    db.execute(
                        """UPDATE letters SET state = 'expired'
                       WHERE letter_id = :id AND state <> 'expired' AND (done_at IS NULL OR done_at > :cutoff)
                       AND (:finished = 0 OR state = 'done')
                       AND COALESCE((SELECT revision FROM inbox_edits WHERE letter_id = :id), 0) = :revision
                       RETURNING source, message_id, done_at""",
                        {"id": selection.letter_id, "revision": selection.revision, "cutoff": cutoff, "finished": finished},
                    )
                ) as cursor:
                    row = cursor.fetchone()
                if row is None:
                    db.rollback()
                    return False
                db.execute(
                    """INSERT OR REPLACE INTO inbox_deleted VALUES (?, ?, ?, ?)""",
                    [row["source"], row["message_id"], selection.letter_id, row["done_at"] or at],
                )
                db.execute(
                    """UPDATE letters SET source = '', source_session = '', destination = '{}', destination_key = '',
                       message_id = '', reply_to = NULL, reply_session = NULL, first_line = '', manifest_digest = '',
                       taken_guardian = NULL, taken_session = NULL, taken_conversation = NULL, taken_at = NULL, done_at = 0, note = NULL
                       WHERE letter_id = ?""",
                    [selection.letter_id],
                )
                db.execute("DELETE FROM inbox_edits WHERE letter_id = ?", [selection.letter_id])
        return True
