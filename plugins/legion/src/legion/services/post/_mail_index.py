import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from legion.services.post._envelope import Envelope, MailView, inbox_revision
from legion.services.post._error import PostError, storage_error
from legion.services.post._inbox_index import (
    INBOX_SCHEMA,
    RESET_LETTER,
    InboxIndex,
    deleted_receipt,
)
from legion.services.post._mailbox import Mailbox
from legion.services.post._reader import Reader
from legion.services.post._topic_data import SavedTopic
from legion.services.post._topic_schema import TOPIC_SCHEMA

_VERSION = 8
BUSY_SECONDS = 5.0
_SCHEMA = """CREATE TABLE letters (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    letter_id TEXT NOT NULL UNIQUE CHECK(length(letter_id) = 32 AND letter_id NOT GLOB '*[^0-9a-f]*'),
    source TEXT NOT NULL,
    source_session TEXT NOT NULL,
    destination TEXT NOT NULL,
    destination_key TEXT NOT NULL,
    message_id TEXT NOT NULL,
    reply_to TEXT,
    reply_session TEXT,
    first_line TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('new', 'taken', 'done', 'expired')),
    saved_at REAL NOT NULL,
    manifest_digest TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    taken_guardian TEXT,
    taken_session TEXT,
    taken_conversation TEXT,
    taken_at REAL,
    done_at REAL,
    note TEXT,
    authority TEXT NOT NULL DEFAULT 'information',
    source_name TEXT,
    topic_name TEXT,
    source_channel TEXT,
    source_topic TEXT,
    source_epoch TEXT,
    what_comes_in TEXT,
    answer_missing INTEGER NOT NULL DEFAULT 0,
    original_destination TEXT,
    original_reply TEXT,
    waiting_since REAL
)"""
_STATEMENTS = (
    _SCHEMA,
    "CREATE INDEX waiting ON letters(destination_key, sequence) WHERE state IN ('new', 'taken')",
    "CREATE INDEX done ON letters(done_at) WHERE done_at IS NOT NULL",
    "CREATE UNIQUE INDEX repeats ON letters(source, message_id) WHERE state IN ('new', 'taken', 'done')",
    *TOPIC_SCHEMA,
    *INBOX_SCHEMA,
)
_REPEAT = """SELECT letters.*, COALESCE(original_destination, destination) AS repeat_destination,
    CASE WHEN original_destination IS NULL THEN reply_to ELSE original_reply END AS repeat_reply
    FROM letters
    WHERE state IN ('new', 'taken', 'done') AND source = ? AND message_id = ?
    AND (done_at IS NULL OR done_at > ?)"""


def insert_letter(
    db: sqlite3.Connection,
    *,
    letter_id: str,
    source: str,
    source_session: str,
    destination: Mailbox,
    message_id: str,
    first_line: str,
    digest: str,
    size: int,
    at: float,
    reply_to: str | None = None,
    reply_session: str | None = None,
    source_name: str | None = None,
    source_topic: SavedTopic | None = None,
    owner_word: bool = False,
    answer_missing: bool = False,
) -> None:
    db.execute(
        """INSERT INTO letters(letter_id, source, source_session, destination, destination_key, message_id,
                   reply_to, reply_session, first_line, state, saved_at, manifest_digest, size,
                   source_name, topic_name, source_channel, source_topic, source_epoch, what_comes_in, authority, answer_missing)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            letter_id,
            source,
            source_session,
            destination.model_dump_json(),
            destination.key,
            message_id,
            reply_to,
            reply_session,
            first_line,
            at,
            digest,
            size,
            source_name,
            source_topic.topic.name if source_topic else None,
            source_topic.channel.id if source_topic else None,
            source_topic.topic.id if source_topic else None,
            source_topic.epoch if source_topic else None,
            source_topic.topic.what_comes_in if source_topic else None,
            "owner_word" if owner_word else "information",
            answer_missing,
        ],
    )


def held_letter(db: sqlite3.Connection, reader: Reader, letter_id: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT * FROM letters WHERE letter_id = ? AND state = 'taken' AND taken_guardian = ? AND taken_session = ?",
        [letter_id, reader.guardian, reader.session],
    ).fetchone()
    if row is None:
        raise PostError("The session no longer holds the letter it is answering", code="conflict")
    return row


def envelope(row: sqlite3.Row) -> Envelope:
    data = dict(row)
    data["source"] = Mailbox(guardian=row["source"]) if row["source_channel"] is None else None
    data["answer_missing"] = bool(row["answer_missing"])
    data["destination"] = Mailbox.model_validate_json(row["destination"])
    return Envelope.model_validate(data)


class MailIndex:
    def __init__(self, path: Path, *, has_packs: bool) -> None:
        self.uri = f"{path.as_uri()}?mode=rw"
        self.available = True
        self.inbox = InboxIndex(self.connection)
        if path.exists():
            try:
                with self.connection() as db:
                    schema = {row[0] for row in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'")}
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    if db.execute("PRAGMA integrity_check").fetchone()[0] == "ok" and version == _VERSION and schema == set(_STATEMENTS):
                        return
            except PostError:
                if self.available:
                    raise
            if has_packs:
                raise PostError("Post index is damaged or incompatible", code="unavailable")
            for file in (path, *(path.with_name(path.name + suffix) for suffix in ("-journal", "-wal", "-shm"))):
                file.unlink(missing_ok=True)
            self.available = True
        with self.connection(create=True) as db:
            db.execute("BEGIN")
            for statement in _STATEMENTS:
                db.execute(statement)
            db.execute(f"PRAGMA user_version = {_VERSION}")

    @contextmanager
    def connection(self, *, create: bool = False, wait: float = BUSY_SECONDS) -> Iterator[sqlite3.Connection]:
        if not self.available:
            raise PostError("Post storage is unavailable", code="unavailable")
        try:
            uri = f"{self.uri}c" if create else self.uri
            with closing(sqlite3.connect(uri, uri=True, timeout=wait)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA secure_delete = ON")
                db.create_function("inbox_revision", 3, inbox_revision, deterministic=True)
                yield db
        except sqlite3.Error as error:
            code = getattr(error, "sqlite_errorcode", 0) & 0xFF
            if code in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}:
                self.available = False
            raise storage_error(error) from None

    @contextmanager
    def transaction(self, *, wait: float = BUSY_SECONDS) -> Iterator[sqlite3.Connection]:
        with self.connection(wait=wait) as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def accept(self, letter_id: str, reader: Reader, destination: Mailbox, message_id: str, reply_to: str | None, first_line: str, digest: str, size: int, at: float, cutoff: float) -> str:
        with self.transaction() as db:
            if receipt := deleted_receipt(db, reader.guardian, message_id, cutoff):
                return receipt
            repeat = db.execute(_REPEAT, [reader.guardian, message_id, cutoff]).fetchone()
            if repeat is not None:
                return self.receipt(repeat, destination, reply_to, digest)
            reply_session = None
            if reply_to is not None:
                original = held_letter(db, reader, reply_to)
                if original["source_channel"] is not None or original["source"] != destination.guardian:
                    raise PostError("A reply goes to the original sender", code="conflict")
                reply_session = original["source_session"]
            db.execute("UPDATE letters SET state = 'expired' WHERE source = ? AND message_id = ? AND state = 'done' AND done_at <= ?", [reader.guardian, message_id, cutoff])
            insert_letter(
                db,
                letter_id=letter_id,
                source=reader.guardian,
                source_session=reader.session,
                destination=destination,
                message_id=message_id,
                first_line=first_line,
                digest=digest,
                size=size,
                at=at,
                reply_to=reply_to,
                reply_session=reply_session,
            )
            return letter_id

    @staticmethod
    def receipt(row: sqlite3.Row, destination: Mailbox, reply_to: str | None, digest: str) -> str:
        if row["repeat_destination"] != destination.model_dump_json() or row["repeat_reply"] != reply_to or row["manifest_digest"] != digest:
            raise PostError("This message ID already names a different letter", code="conflict")
        return row["letter_id"]

    def repeat(self, source: str, message_id: str, cutoff: float) -> sqlite3.Row | None:
        with self.connection() as db:
            return db.execute(_REPEAT, [source, message_id, cutoff]).fetchone()

    def waiting(self, reader: Reader, mailboxes: str, after: int, limit: int, view: MailView) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """SELECT * FROM letters WHERE state IN ('new', 'taken') AND sequence > :after AND (
                       (:view IN ('all', 'taken') AND taken_session = :session)
                    OR (:view IN ('all', 'waiting') AND destination_key IN (SELECT value FROM json_each(:mailboxes)))
                    OR (:view IN ('all', 'others') AND taken_guardian = :guardian AND taken_session <> :session)
                ) ORDER BY sequence LIMIT :limit""",
                {"view": view, "session": reader.session, "guardian": reader.guardian, "mailboxes": mailboxes, "after": after, "limit": limit},
            ).fetchall()

    def letter_ids(self) -> set[str]:
        with self.connection() as db:
            return {row[0] for row in db.execute("SELECT letter_id FROM letters UNION SELECT id FROM outgoing_packs")}

    def lookup(self, letter_id: str) -> sqlite3.Row | None:
        with self.connection() as db:
            return db.execute("SELECT * FROM letters WHERE letter_id = ? AND state IN ('new', 'taken', 'done')", [letter_id]).fetchone()

    def update_letter(self, sql: str, values: list[str | float | None]) -> sqlite3.Row | None:
        with self.connection() as db, closing(db.execute(sql, values)) as cursor:
            return cursor.fetchone()

    def take(self, letter_id: str, guardian: str, session: str, conversation: str, at: float) -> sqlite3.Row | None:
        return self.update_letter(
            """UPDATE letters SET state = 'taken', taken_guardian = ?, taken_session = ?, taken_conversation = ?, taken_at = ?
               WHERE letter_id = ? AND state = 'new' RETURNING *""",
            [guardian, session, conversation, at, letter_id],
        )

    def put_back(self, letter_id: str, guardian: str, taken_at: float, at: float) -> sqlite3.Row | None:
        return self.update_letter(
            f"{RESET_LETTER}, waiting_since = ? WHERE letter_id = ? AND state = 'taken' AND taken_guardian = ? AND taken_at = ? RETURNING *",
            [at, letter_id, guardian, taken_at],
        )

    def release_missing(self, letter_id: str, session: str) -> None:
        with self.connection() as db:
            db.execute(f"{RESET_LETTER} WHERE letter_id = ? AND state = 'taken' AND taken_session = ?", [letter_id, session])

    def finish(self, letter_id: str, guardian: str, session: str, at: float, note: str | None) -> sqlite3.Row | None:
        return self.update_letter(
            """UPDATE letters SET state = 'done', done_at = ?, note = ?
               WHERE letter_id = ? AND state = 'taken' AND taken_guardian = ? AND taken_session = ? RETURNING *""",
            [at, note, letter_id, guardian, session],
        )

    def expire(self, cutoff: float) -> str | None:
        with self.connection() as db:
            if db.execute("SELECT 1 FROM inbox_deleted WHERE done_at <= ? LIMIT 1", [cutoff]).fetchone():
                db.execute("DELETE FROM inbox_deleted WHERE done_at <= ?", [cutoff])
            row = db.execute("SELECT letter_id, state FROM letters WHERE done_at <= ? ORDER BY state = 'expired', done_at LIMIT 1", [cutoff]).fetchone()
            if row is None:
                return None
            if row["state"] == "done":
                db.execute("UPDATE letters SET state = 'expired' WHERE letter_id = ? AND state = 'done'", [row["letter_id"]])
            return row["letter_id"]

    def forget(self, letter_id: str) -> None:
        with self.connection() as db:
            db.execute("DELETE FROM letters WHERE letter_id = ? AND state = 'expired'", [letter_id])
