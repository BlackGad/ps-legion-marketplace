import os
import sqlite3
from contextlib import closing
from pathlib import Path

from legion.services.post._envelope import Envelope
from legion.services.post._error import PostError
from legion.services.post._mailbox import Mailbox


_SCHEMA = """CREATE TABLE letters (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    letter_id TEXT NOT NULL UNIQUE CHECK(length(letter_id) = 32 AND letter_id NOT GLOB '*[^0-9a-f]*'),
    source_repo TEXT NOT NULL,
    source_guardian TEXT NOT NULL,
    destination_repo TEXT NOT NULL,
    destination_guardian TEXT NOT NULL,
    message_id TEXT NOT NULL,
    reply_to TEXT,
    saved_at REAL NOT NULL,
    manifest_digest TEXT NOT NULL,
    size INTEGER NOT NULL CHECK(size >= 0),
    delivered_at REAL,
    delivered_by TEXT,
    handled_at REAL,
    handled_by TEXT,
    UNIQUE(source_repo, source_guardian, message_id)
)"""
_PENDING = "CREATE INDEX pending ON letters(destination_repo, destination_guardian, sequence) WHERE handled_at IS NULL"
_HANDLED = "CREATE INDEX handled ON letters(handled_at) WHERE handled_at IS NOT NULL"


# The caller serializes SQLite access.
class MailIndex:
    def __init__(self, path: Path) -> None:
        creating = not path.exists()
        mode = "rwc" if creating else "rw"
        db = sqlite3.connect(f"{path.as_uri()}?mode={mode}", uri=True, check_same_thread=False)
        try:
            with db:
                if creating:
                    db.execute(_SCHEMA)
                    db.execute(_PENDING)
                    db.execute(_HANDLED)
                    db.execute("PRAGMA user_version = 1")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                schema = {row[0] for row in db.execute("SELECT sql FROM sqlite_schema WHERE name IN ('letters', 'pending', 'handled')")}
                if version != 1 or schema != {_SCHEMA, _PENDING, _HANDLED} or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise PostError("Post index is damaged or incompatible")
            db.row_factory = sqlite3.Row
        except BaseException:
            db.close()
            raise
        self._db = db

    def close(self) -> None:
        self._db.close()

    @staticmethod
    def envelope(row: sqlite3.Row) -> Envelope:
        return Envelope(
            letter_id=row["letter_id"],
            sequence=row["sequence"],
            source=Mailbox(repository=Path(row["source_repo"]), guardian=row["source_guardian"]),
            destination=Mailbox(repository=Path(row["destination_repo"]), guardian=row["destination_guardian"]),
            message_id=row["message_id"],
            reply_to=row["reply_to"],
            saved_at=row["saved_at"],
            delivered_at=row["delivered_at"],
            delivered_by=row["delivered_by"],
            handled_at=row["handled_at"],
            handled_by=row["handled_by"],
        )

    def repeat(self, source: Mailbox, message_id: str) -> sqlite3.Row | None:
        return self._db.execute(
            "SELECT * FROM letters WHERE source_repo = ? AND source_guardian = ? AND message_id = ?",
            (os.path.normcase(str(source.repository)), source.guardian, message_id),
        ).fetchone()

    def check_capacity(self, source: Mailbox, *, source_count: int, source_size: int, home_count: int, home_size: int) -> None:
        row = self._db.execute(
            """SELECT count(*) AS total, coalesce(sum(size), 0) AS bytes,
                      count(*) FILTER (WHERE source_repo = :repo AND source_guardian = :guardian) AS source_total,
                      coalesce(sum(size) FILTER (WHERE source_repo = :repo AND source_guardian = :guardian), 0) AS source_bytes
               FROM letters""",
            {"repo": os.path.normcase(str(source.repository)), "guardian": source.guardian},
        ).fetchone()
        if row["source_total"] + source_count > 1_000 or row["source_bytes"] + source_size > 256 * 1024**2:
            raise PostError("Post source capacity reached")
        if row["total"] + home_count > 10_000 or row["bytes"] + home_size > 1024**3:
            raise PostError("Post home capacity reached")

    def save(self, letter_id: str, source: Mailbox, destination: Mailbox, message_id: str, reply_to: str | None, saved_at: float, manifest_digest: str, size: int) -> None:
        with self._db:
            self._db.execute(
                """INSERT INTO letters
                    (letter_id, source_repo, source_guardian, destination_repo, destination_guardian, message_id, reply_to, saved_at, manifest_digest, size)
                    VALUES (:letter_id, :source_repo, :source_guardian, :destination_repo, :destination_guardian,
                            :message_id, :reply_to, :saved_at, :manifest_digest, :size)""",
                {
                    "letter_id": letter_id,
                    "source_repo": os.path.normcase(str(source.repository)),
                    "source_guardian": source.guardian,
                    "destination_repo": os.path.normcase(str(destination.repository)),
                    "destination_guardian": destination.guardian,
                    "message_id": message_id,
                    "reply_to": reply_to,
                    "saved_at": saved_at,
                    "manifest_digest": manifest_digest,
                    "size": size,
                },
            )

    def pending(self, destination: Mailbox, after: int, limit: int) -> list[Envelope]:
        return [
            self.envelope(row)
            for row in self._db.execute(
                """SELECT * FROM letters WHERE destination_repo = ? AND destination_guardian = ? AND handled_at IS NULL AND sequence > ?
                   ORDER BY sequence LIMIT ?""",
                (os.path.normcase(str(destination.repository)), destination.guardian, after, limit),
            )
        ]

    def addressed(self, destination: Mailbox, letter_id: str, cutoff: float) -> sqlite3.Row:
        row = self._db.execute(
            """SELECT * FROM letters WHERE letter_id = ? AND destination_repo = ? AND destination_guardian = ?
               AND (handled_at IS NULL OR handled_at > ?)""",
            (letter_id, os.path.normcase(str(destination.repository)), destination.guardian, cutoff),
        ).fetchone()
        if row is None:
            raise PostError("Letter not found in this mailbox", code="missing")
        return row

    def deliver(self, letter_id: str, session: str, at: float) -> None:
        with self._db:
            self._db.execute("UPDATE letters SET delivered_by = ?, delivered_at = ? WHERE letter_id = ? AND delivered_at IS NULL", (session, at, letter_id))

    def handle(self, letter_id: str, session: str, at: float) -> None:
        with self._db:
            self._db.execute("UPDATE letters SET handled_by = ?, handled_at = ? WHERE letter_id = ? AND delivered_at IS NOT NULL AND handled_at IS NULL", (session, at, letter_id))

    def expire(self, cutoff: float, *, letter_id: str | None = None) -> list[str]:
        with (
            self._db,
            closing(
                self._db.execute(
                    """DELETE FROM letters WHERE sequence IN (
                    SELECT sequence FROM letters WHERE handled_at <= :cutoff
                    AND (:letter_id IS NULL OR letter_id = :letter_id) ORDER BY handled_at LIMIT 64
                   ) RETURNING letter_id""",
                    {"cutoff": cutoff, "letter_id": letter_id},
                )
            ) as deleted,
        ):
            return [row["letter_id"] for row in deleted]

    def referenced_packs(self) -> set[str]:
        return {row["letter_id"] for row in self._db.execute("SELECT letter_id FROM letters")}
