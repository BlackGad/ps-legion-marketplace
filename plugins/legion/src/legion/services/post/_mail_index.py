import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from legion.services.post._envelope import Envelope
from legion.services.post._error import PostError, storage_error
from legion.services.post._mailbox import Mailbox


_VERSION = 3
_SCHEMA = """CREATE TABLE letters (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    letter_id TEXT NOT NULL UNIQUE CHECK(length(letter_id) = 32 AND letter_id NOT GLOB '*[^0-9a-f]*'),
    source TEXT NOT NULL,
    destination TEXT NOT NULL,
    destination_key TEXT NOT NULL,
    message_id TEXT NOT NULL,
    reply_to TEXT,
    state TEXT NOT NULL CHECK(state IN ('incoming', 'new', 'taken', 'done', 'expired')),
    saved_at REAL CHECK((state = 'incoming') = (saved_at IS NULL)),
    manifest_digest TEXT NOT NULL,
    part_count INTEGER NOT NULL CHECK(part_count >= 0),
    taken_guardian TEXT,
    taken_session TEXT,
    taken_conversation TEXT,
    taken_at REAL,
    done_at REAL,
    note TEXT
)"""
_STATEMENTS = (
    _SCHEMA,
    "CREATE INDEX waiting ON letters(destination_key, sequence) WHERE state IN ('new', 'taken')",
    "CREATE INDEX done ON letters(done_at) WHERE done_at IS NOT NULL",
    "CREATE UNIQUE INDEX repeats ON letters(source, message_id) WHERE state IN ('new', 'taken', 'done')",
)
_RESET = """UPDATE letters SET state = 'new', taken_guardian = NULL, taken_session = NULL,
    taken_conversation = NULL, taken_at = NULL"""


def envelope(row: sqlite3.Row) -> Envelope:
    data = dict(row)
    data["source"] = Mailbox(guardian=row["source"])
    data["destination"] = Mailbox.model_validate_json(row["destination"])
    return Envelope.model_validate(data)


class MailIndex:
    def __init__(self, path: Path) -> None:
        self.uri = f"{path.as_uri()}?mode=rw"
        self.available = True
        with self.connection(create=not path.exists()) as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise PostError("Post index is damaged or incompatible", code="unavailable")
            schema = {row[0] for row in db.execute("SELECT sql FROM sqlite_schema WHERE name IN ('letters', 'waiting', 'done', 'repeats')")}
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == _VERSION and schema == set(_STATEMENTS):
                return
            if db.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table' LIMIT 1").fetchone() is not None:
                raise PostError("Post index is damaged or incompatible", code="unavailable")
            db.execute("BEGIN")
            for statement in _STATEMENTS:
                db.execute(statement)
            db.execute(f"PRAGMA user_version = {_VERSION}")

    @contextmanager
    def connection(self, *, create: bool = False) -> Iterator[sqlite3.Connection]:
        if not self.available:
            raise PostError("Post storage is unavailable", code="unavailable")
        try:
            uri = f"{self.uri}c" if create else self.uri
            with closing(sqlite3.connect(uri, uri=True)) as db, db:
                db.row_factory = sqlite3.Row
                yield db
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xFF
            if code in {sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_NOTADB}:
                self.available = False
            raise storage_error(error) from None

    def register(self, letter_id: str, source: str, destination: Mailbox, message_id: str, reply_to: str | None, digest: str, part_count: int) -> None:
        with self.connection() as db:
            db.execute(
                """INSERT INTO letters (letter_id, source, destination, destination_key, message_id, reply_to, state, manifest_digest, part_count)
                   VALUES (?, ?, ?, ?, ?, ?, 'incoming', ?, ?)""",
                [letter_id, source, destination.model_dump_json(), destination.key, message_id, reply_to, digest, part_count],
            )

    def accept(self, letter_id: str, at: float, session: str) -> str:
        with self.connection() as db:
            # Assign a fresh sequence in acceptance order. The unique sender entry arbitrates simultaneous retries.
            with closing(
                db.execute(
                    """INSERT OR IGNORE INTO letters (letter_id, source, destination, destination_key, message_id, reply_to, state, saved_at, manifest_digest, part_count)
                   SELECT letter_id, source, destination, destination_key, message_id, reply_to, 'new', ?, manifest_digest, part_count
                   FROM letters incoming WHERE letter_id = ? AND state = 'incoming'
                   AND NOT EXISTS (SELECT 1 FROM letters accepted WHERE accepted.state IN ('new', 'taken', 'done')
                       AND accepted.source = incoming.source AND accepted.message_id = incoming.message_id)
                   AND (incoming.reply_to IS NULL OR EXISTS (SELECT 1 FROM letters original WHERE original.letter_id = incoming.reply_to
                       AND original.state = 'taken' AND original.taken_session = ? AND original.taken_guardian = incoming.source))
                   ON CONFLICT(letter_id) DO UPDATE SET state = 'new', sequence = excluded.sequence, saved_at = excluded.saved_at
                   RETURNING letter_id""",
                    [at, letter_id, session],
                )
            ) as cursor:
                accepted = cursor.fetchone()
            if accepted is not None:
                return letter_id
            row = db.execute(
                """SELECT accepted.letter_id, accepted.destination = incoming.destination
                       AND accepted.manifest_digest = incoming.manifest_digest AND accepted.reply_to IS incoming.reply_to AS matches
                   FROM letters incoming JOIN letters accepted USING (source, message_id)
                   WHERE incoming.letter_id = ? AND accepted.state IN ('new', 'taken', 'done')""",
                [letter_id],
            ).fetchone()
            if row is None:
                raise PostError("The session no longer holds the letter it is answering", code="conflict")
            if not row["matches"]:
                raise PostError("This message ID already names a different letter", code="conflict")
            return row["letter_id"]

    def repeat(self, source: str, message_id: str) -> sqlite3.Row | None:
        with self.connection() as db:
            return db.execute("SELECT * FROM letters WHERE state IN ('new', 'taken', 'done') AND source = ? AND message_id = ?", [source, message_id]).fetchone()

    def waiting(self, mailboxes: str, after: int, limit: int) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """SELECT * FROM letters WHERE state IN ('new', 'taken') AND sequence > ?
                   AND destination_key IN (SELECT value FROM json_each(?)) ORDER BY sequence LIMIT ?""",
                [after, mailboxes, limit],
            ).fetchall()

    def lookup(self, letter_id: str) -> sqlite3.Row | None:
        with self.connection() as db:
            return db.execute("SELECT * FROM letters WHERE letter_id = ? AND state IN ('new', 'taken', 'done')", [letter_id]).fetchone()

    def take(self, letter_id: str, guardian: str, session: str, conversation: str, at: float) -> sqlite3.Row | None:
        with (
            self.connection() as db,
            closing(
                db.execute(
                    """UPDATE letters SET state = 'taken', taken_guardian = ?, taken_session = ?, taken_conversation = ?, taken_at = ?
               WHERE letter_id = ? AND state = 'new' RETURNING *""",
                    [guardian, session, conversation, at, letter_id],
                )
            ) as cursor,
        ):
            return cursor.fetchone()

    def put_back(self, letter_id: str, guardian: str) -> bool:
        with self.connection() as db:
            return db.execute(f"{_RESET} WHERE letter_id = ? AND state = 'taken' AND taken_guardian = ?", [letter_id, guardian]).rowcount == 1

    def release_missing(self, letter_id: str, session: str) -> None:
        with self.connection() as db:
            db.execute(f"{_RESET} WHERE letter_id = ? AND state = 'taken' AND taken_session = ?", [letter_id, session])

    def finish(self, letter_id: str, guardian: str, session: str, at: float, note: str | None) -> sqlite3.Row | None:
        with (
            self.connection() as db,
            closing(
                db.execute(
                    """UPDATE letters SET state = 'done', done_at = ?, note = ?
               WHERE letter_id = ? AND state = 'taken' AND taken_guardian = ? AND taken_session = ? RETURNING *""",
                    [at, note, letter_id, guardian, session],
                )
            ) as cursor,
        ):
            return cursor.fetchone()

    def incoming(self) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute("SELECT letter_id, part_count FROM letters WHERE state = 'incoming'").fetchall()

    def is_incoming(self, letter_id: str) -> bool:
        with self.connection() as db:
            return db.execute("SELECT 1 FROM letters WHERE letter_id = ? AND state = 'incoming'", [letter_id]).fetchone() is not None

    def expire(self, cutoff: float, *, letter_id: str | None = None) -> list[sqlite3.Row]:
        with self.connection() as db:
            rows = db.execute(
                """SELECT letter_id, part_count FROM letters WHERE done_at <= :cutoff
                   AND (:letter_id IS NULL OR letter_id = :letter_id) ORDER BY state = 'expired', done_at LIMIT 64""",
                {"cutoff": cutoff, "letter_id": letter_id},
            ).fetchall()
            if rows:
                db.executemany("UPDATE letters SET state = 'expired' WHERE letter_id = ? AND state = 'done'", [(row["letter_id"],) for row in rows])
            return rows

    def forget(self, letter_id: str) -> None:
        with self.connection() as db:
            db.execute("DELETE FROM letters WHERE letter_id = ? AND state IN ('incoming', 'expired')", [letter_id])
