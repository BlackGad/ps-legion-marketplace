import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager, closing

from legion.services.post._inbox_models import ExpiringLetters, InboxSelection
from legion.services.post._mailbox import Mailbox

RESET_LETTER = """UPDATE letters SET state = 'new', taken_guardian = NULL, taken_session = NULL,
    taken_conversation = NULL, taken_at = NULL"""
_MATCH_REVISION = "letter_id = :id AND inbox_revision(state, taken_at, destination_key) = :revision"


class InboxIndex:
    def __init__(self, connection: Callable[[], AbstractContextManager[sqlite3.Connection]]) -> None:
        self.connection = connection

    def rows(self, cutoff: float, *, finished: bool, reply_to: str | None) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """SELECT * FROM letters WHERE (done_at IS NULL OR done_at > :cutoff)
                   AND ((:reply IS NOT NULL AND COALESCE(reply_to, quoted_message_id) = :reply)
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
                    f"""{RESET_LETTER}, waiting_since = :at,
                   destination = json_set(destination, '$.guardian', :guardian), destination_key = :key,
                   reply_to = NULL, quoted_message_id = NULL, reply_session = NULL, authority = 'information', order_right = NULL
                   WHERE {_MATCH_REVISION} AND state IN ('new', 'taken') AND destination_key <> :key""",
                    params,
                ).rowcount
            )

    def delete(self, cutoff: float, *, selection: InboxSelection | None = None, oldest: float = 0, read_at: float = 0) -> list[str]:
        with self.connection() as db:
            return self._deleted_ids(
                db,
                """DELETE FROM letters
                WHERE ((:id IS NULL AND state = 'done' AND done_at BETWEEN :oldest AND :read_at)
                    OR (letter_id = :id AND inbox_revision(state, taken_at, destination_key) = :revision))
                AND (done_at IS NULL OR done_at > :cutoff)
                RETURNING letter_id""",
                {"id": selection.letter_id if selection else None, "revision": selection.revision if selection else None, "cutoff": cutoff, "oldest": oldest, "read_at": read_at},
            )

    def expire(self, db: sqlite3.Connection, cutoff: float, limit: int) -> list[str]:
        return self._deleted_ids(
            db,
            """DELETE FROM letters WHERE letter_id IN (SELECT letter_id FROM letters WHERE done_at <= :cutoff ORDER BY done_at LIMIT :limit)
            RETURNING letter_id""",
            {"cutoff": cutoff, "limit": limit},
        )

    @staticmethod
    def _deleted_ids(db: sqlite3.Connection, sql: str, values: dict[str, str | float | None]) -> list[str]:
        with closing(db.execute(sql, values)) as cursor:
            return [row["letter_id"] for row in cursor.fetchall()]
