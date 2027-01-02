import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from typing import Literal

from legion.core import _files
from legion.services.post._channel_overview import ChannelHealth
from legion.services.post._envelope import Envelope, MailView, inbox_revision
from legion.services.post._error import PostError, storage_error
from legion.services.post._inbox_models import ExpiringLetters, InboxSelection
from legion.services.post._mailbox import Mailbox
from legion.services.post._pack_files import PackFiles
from legion.services.post._reader import Reader
from legion.services.post._receipts import PLANNED_SOURCE, RECEIPTS_SCHEMA, Receipts
from legion.services.post._saved_topic import SavedTopic
from legion.services.post._store_format import STORE_FORMAT
from legion.services.post._store_summary import SUMMARY_SCHEMA, StoreSummary, store_recovery
from legion.services.post._topic_data import Channel
from legion.services.post._topic_schema import TOPIC_SCHEMA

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
    quoted_message_id TEXT,
    reply_session TEXT,
    first_line TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('new', 'taken', 'done')),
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
    waiting_since REAL,
    order_right TEXT
)"""
# However a right to give orders ends, its open orders become information in the same write.
_ORDERS_END = """CREATE TRIGGER orders_end AFTER UPDATE OF orders_id ON topics WHEN OLD.orders_id IS NOT NEW.orders_id
BEGIN
    UPDATE letters SET authority = 'information', order_right = NULL WHERE order_right = OLD.orders_id AND state <> 'done';
END"""
_STATEMENTS = (
    _SCHEMA,
    "CREATE INDEX waiting ON letters(destination_key, sequence) WHERE state IN ('new', 'taken')",
    "CREATE INDEX done ON letters(done_at) WHERE done_at IS NOT NULL",
    *TOPIC_SCHEMA,
    *RECEIPTS_SCHEMA,
    _ORDERS_END,
    *SUMMARY_SCHEMA,
)


def offline_channels(home: Path) -> list[ChannelHealth]:
    try:
        index = PackFiles.existing_index(home)
        if index is not None:
            with closing(sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True, timeout=0.2)) as db:
                rows = db.execute("SELECT id, json_extract(data, '$.name'), json_extract(data, '$.binding.kind') FROM channels WHERE removed = 0 ORDER BY id")
                return [ChannelHealth(id=id, name=name, kind=kind or "own-program") for id, name, kind in rows]
    except (OSError, ValueError, sqlite3.Error, PostError):
        pass  # Status reports why the live channel states are unavailable.
    return []


def _initialize(db: sqlite3.Connection) -> None:
    for statement in _STATEMENTS:
        db.execute(statement)
    db.execute(f"PRAGMA user_version = {STORE_FORMAT}")


def _reset(db: sqlite3.Connection) -> None:
    # The new index commits before recovery removes packs. An interrupted reset keeps a usable index.
    objects = db.execute(
        """SELECT type, name FROM sqlite_schema WHERE name NOT GLOB 'sqlite_*'
           AND type IN ('view', 'trigger', 'table') ORDER BY type DESC, name"""
    ).fetchall()
    for kind, name in objects:
        identifier = name.replace('"', '""')
        db.execute(f'DROP {kind} IF EXISTS "{identifier}"')
    _initialize(db)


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
    quoted_message_id: str | None = None,
    source_name: str | None = None,
    source_topic: SavedTopic | None = None,
    authority: Literal["information", "owner_word", "order"] = "information",
    order_right: str | None = None,
    answer_missing: bool = False,
) -> None:
    db.execute(
        """INSERT INTO letters(letter_id, source, source_session, destination, destination_key, message_id,
                   reply_to, quoted_message_id, reply_session, first_line, state, saved_at, manifest_digest, size,
                   source_name, topic_name, source_channel, source_topic, source_epoch, what_comes_in, authority, order_right, answer_missing)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            letter_id,
            source,
            source_session,
            destination.model_dump_json(),
            destination.key,
            message_id,
            reply_to,
            quoted_message_id,
            reply_session,
            first_line,
            at,
            digest,
            size,
            source_name,
            source_topic.letter_topic_name if source_topic else None,
            source_topic.channel.id if source_topic else None,
            source_topic.topic.id if source_topic else None,
            source_topic.epoch if source_topic else None,
            source_topic.topic.what_comes_in if source_topic else None,
            authority,
            order_right,
            answer_missing,
        ],
    )


def read_channel(db: sqlite3.Connection, channel: str) -> Channel | None:
    row = db.execute("SELECT data FROM channels WHERE id = ? AND removed = 0", [channel]).fetchone()
    return Channel.model_validate_json(row["data"]) if row is not None else None


def drop_orders(db: sqlite3.Connection, channel: str) -> None:
    # The open orders of a channel become information, while its topics keep their right.
    db.execute("UPDATE letters SET authority = 'information', order_right = NULL WHERE source_channel = ? AND order_right IS NOT NULL AND state <> 'done'", [channel])


def missing_letter() -> PostError:
    return PostError("Letter not found in this mailbox. It may have been deleted or its kept time has ended.", code="missing")


def may_answer(row: sqlite3.Row, reader: Reader) -> bool:
    # A session answers the letter it has taken. A done letter is answered by any session of the Guardian that finished it.
    return row["taken_guardian"] == reader.guardian and (row["state"] == "done" or row["taken_session"] == reader.session)


def answerable_letter(db: sqlite3.Connection, reader: Reader, letter_id: str, cutoff: float) -> sqlite3.Row:
    row = db.execute("SELECT * FROM letters WHERE letter_id = ? AND (done_at IS NULL OR done_at > ?)", [letter_id, cutoff]).fetchone()
    if row is None or (row["taken_guardian"] != reader.guardian and row["destination_key"] not in reader.mailboxes):
        raise missing_letter()
    if not may_answer(row, reader):
        raise PostError("This session has not taken the letter and its Guardian has not finished it", code="conflict")
    return row


def previous_version(db: sqlite3.Connection, channel: str, topic: str | None, epoch: str, edits: str, cutoff: float, *, before: int = 2**63 - 1) -> sqlite3.Row | None:
    # A channel letter uses reply_to for the provider ID of the original version.
    return db.execute(
        """SELECT * FROM letters WHERE source_channel = ? AND source_topic IS ? AND source_epoch = ?
           AND (message_id = ? OR reply_to = ?) AND (done_at IS NULL OR done_at > ?) AND sequence < ?
           ORDER BY sequence DESC LIMIT 1""",
        [channel, topic, epoch, edits, edits, cutoff, before],
    ).fetchone()


def envelope(row: sqlite3.Row) -> Envelope:
    data = dict(row)
    # Keep the reason for an order check while showing the older letter as information.
    if data["authority"] == "edited":
        data["authority"] = "information"
    data["source"] = Mailbox(guardian=row["source"]) if row["source_channel"] is None and row["source"] else None
    if row["source_channel"] is not None:
        data["edits"] = row["reply_to"]
        data["reply_to"] = row["quoted_message_id"]
    data["answer_missing"] = bool(row["answer_missing"])
    data["destination"] = Mailbox.model_validate_json(row["destination"])
    return Envelope.model_validate(data)


RESET_LETTER = """UPDATE letters SET state = 'new', taken_guardian = NULL, taken_session = NULL,
    taken_conversation = NULL, taken_at = NULL"""
_DELETED_HOLDERS = "taken_session IN (SELECT value FROM json_each(?))"
_RELEASE_DELETED = f"{RESET_LETTER} WHERE state = 'taken' AND {_DELETED_HOLDERS} AND (? IS NULL OR letter_id = ?)"
_MATCH_REVISION = "letter_id = :id AND inbox_revision(state, taken_at, destination_key) = :revision"
_LETTER_COLUMNS = """*, (SELECT json_extract(data, '$.binding.kind') FROM channels
                         WHERE id = letters.source_channel AND removed = 0) AS source_kind"""


class MailIndex:
    def __init__(
        self, path: Path, receipts: Receipts, session_exists: Callable[[str], bool], finished_days: Callable[[], int | None], *, packs: set[str], planned_ids: Callable[[], set[str] | None]
    ) -> None:
        self.session_exists = session_exists
        self.finished_days = finished_days
        self.receipts = receipts
        self.planned_ids = planned_ids
        self.uri = f"{path.as_uri()}?mode=rw"
        self.available = True
        if path.exists():
            try:
                with self.connection() as db:
                    db.execute("BEGIN")
                    version = db.execute("PRAGMA user_version").fetchone()[0]
                    if db.execute("PRAGMA integrity_check").fetchone()[0] == "ok":
                        if version == STORE_FORMAT:
                            return
                        if version:
                            try:
                                summary = StoreSummary.read(db, version, packs=packs)
                            except (ValueError, sqlite3.Error):
                                raise store_recovery(path.parent, version=version) from None
                            if (summary is not None and summary.has_pending) or receipts.pending_plans(db, planned_ids()):
                                raise store_recovery(path.parent, version=version)
                            _reset(db)
                            return
            except PostError:
                if self.available:
                    raise
            if packs:
                raise store_recovery(path.parent)
            for file in (path, *(path.with_name(path.name + suffix) for suffix in ("-journal", "-wal", "-shm"))):
                _files.delete_file(file, missing_ok=True)
            self.available = True
        with self.connection(create=True) as db:
            db.execute("BEGIN")
            _initialize(db)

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
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    def accept(
        self, letter_id: str, reader: Reader, destination: Mailbox, message_id: str, reply_to: str | None, first_line: str, digest: str, size: int, at: float, content: str, *, planned: bool = False
    ) -> str:
        source = PLANNED_SOURCE if planned else reader.guardian
        cutoff = float("-inf") if planned else None
        with self.transaction() as db:
            if receipt := self.receipts.find(db, "letter", source, message_id, cutoff=cutoff):
                return self.receipts.check("letter", receipt, content)
            reply_session = None
            if reply_to is not None:
                original = answerable_letter(db, reader, reply_to, self.finished_cutoff())
                if original["source_channel"] is not None or original["source"] != destination.guardian:
                    raise PostError("A reply goes to the original sender", code="conflict")
                reply_session = original["source_session"]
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
            self.receipts.save(db, "letter", source, message_id, content, letter_id)
            return letter_id

    def delivered_plan(self, letter_id: str) -> bool:
        return self.planned_receipt(letter_id) is not None

    def planned_receipt(self, letter_id: str) -> str | None:
        with self.connection() as db:
            receipt = self.receipts.find(db, "letter", PLANNED_SOURCE, letter_id, cutoff=float("-inf"))
        return None if receipt is None else receipt["answer"]

    def delivered_plans(self) -> set[str]:
        with self.connection() as db:
            return {row["message_id"] for row in db.execute("SELECT message_id FROM receipts WHERE kind = 'letter' AND source = ?", [PLANNED_SOURCE])}

    def repeat(self, source: str, message_id: str, content: str) -> str | None:
        with self.connection() as db:
            receipt = self.receipts.find(db, "letter", source, message_id)
        return None if receipt is None else self.receipts.check("letter", receipt, content)

    def finished_cutoff(self, days: int | None = None) -> float:
        if days is None:
            days = self.finished_days()
        return float("-inf") if days is None else self.receipts.clock() - days * 86400

    # One small pass in one write, so the owner's number is read just before the letters go.
    def clean(self, limit: int) -> list[str]:
        with self.transaction() as db:
            plans = None
            with suppress(OSError, PostError):
                plans = self.planned_ids()
            self.receipts.prune(db, limit, plans)
            return self._deleted_ids(
                db,
                "DELETE FROM letters WHERE letter_id IN (SELECT letter_id FROM letters WHERE done_at <= :cutoff ORDER BY done_at LIMIT :limit) RETURNING letter_id",
                {"cutoff": self.finished_cutoff(), "limit": limit},
            )

    def waiting(self, reader: Reader, mailboxes: str, after: int, limit: int, view: MailView) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """SELECT letters.*, json_extract(channel.data, '$.binding.kind') AS source_kind
                   FROM letters LEFT JOIN channels AS channel ON channel.id = letters.source_channel AND channel.removed = 0
                   WHERE state IN ('new', 'taken') AND sequence > :after AND (
                       (:view IN ('all', 'taken') AND taken_session = :session)
                    OR (:view IN ('all', 'waiting') AND (:view = 'all' OR state = 'new') AND destination_key IN (SELECT value FROM json_each(:mailboxes)))
                    OR (:view IN ('all', 'others') AND taken_guardian = :guardian AND taken_session <> :session)
                   ) ORDER BY sequence LIMIT :limit""",
                {"view": view, "session": reader.session, "guardian": reader.guardian, "mailboxes": mailboxes, "after": after, "limit": limit},
            ).fetchall()

    def letter_ids(self) -> set[str]:
        with self.connection() as db:
            return {row[0] for row in db.execute("SELECT letter_id FROM letters UNION SELECT id FROM outgoing_packs")}

    def lookup(self, letter_id: str, cutoff: float = float("-inf")) -> sqlite3.Row | None:
        with self.connection() as db:
            return db.execute(
                """SELECT letters.*, json_extract(channel.data, '$.binding.kind') AS source_kind
                   FROM letters LEFT JOIN channels AS channel ON channel.id = letters.source_channel AND channel.removed = 0
                   WHERE letter_id = ? AND (done_at IS NULL OR done_at > ?)""",
                [letter_id, cutoff],
            ).fetchone()

    def update_letter(self, sql: str, values: list[str | float | None]) -> sqlite3.Row | None:
        with self.connection() as db, closing(db.execute(f"{sql} RETURNING {_LETTER_COLUMNS}", values)) as cursor:
            return cursor.fetchone()

    @staticmethod
    def take(db: sqlite3.Connection, letter_id: str, reader: Reader, at: float) -> sqlite3.Row | None:
        sql = """UPDATE letters SET state = 'taken', taken_guardian = ?, taken_session = ?, taken_conversation = ?, taken_at = ?
                 WHERE letter_id = ? AND state = 'new'"""
        with closing(db.execute(f"{sql} RETURNING {_LETTER_COLUMNS}", [reader.guardian, reader.session, reader.conversation, at, letter_id])) as cursor:
            return cursor.fetchone()

    def put_back(self, letter_id: str, guardian: str, taken_at: float, at: float) -> sqlite3.Row | None:
        return self.update_letter(
            f"{RESET_LETTER}, waiting_since = ? WHERE letter_id = ? AND state = 'taken' AND taken_guardian = ? AND taken_at = ?",
            [at, letter_id, guardian, taken_at],
        )

    def _exists(self, session: str) -> bool:
        try:
            return self.session_exists(session)
        except OSError as error:
            raise storage_error(error) from None
        except ValueError:
            raise PostError("Post could not check the letter's session", code="unavailable") from None

    def release_deleted(self) -> None:
        with self.connection() as db:
            sessions = [row[0] for row in db.execute("SELECT DISTINCT taken_session FROM letters WHERE state = 'taken'")]
        deleted = []
        for session in sessions:
            with suppress(PostError):
                if not self._exists(session):
                    deleted.append(session)
        if deleted:
            self._release(deleted)

    def _release(self, sessions: list[str], letter_id: str | None = None) -> None:
        with self.connection() as db:
            db.execute(_RELEASE_DELETED, [json.dumps(sessions), letter_id, letter_id])

    def current(self, row: sqlite3.Row) -> sqlite3.Row | None:
        if row["state"] != "taken" or self._exists(row["taken_session"]):
            return row
        self._release([row["taken_session"]], row["letter_id"])
        return self.lookup(row["letter_id"])

    def finish(self, letter_id: str, guardian: str, session: str, at: float, note: str | None) -> sqlite3.Row | None:
        return self.update_letter(
            """UPDATE letters SET state = 'done', done_at = ?, note = ?
               WHERE letter_id = ? AND state = 'taken' AND taken_guardian = ? AND taken_session = ?""",
            [at, note, letter_id, guardian, session],
        )

    def inbox_rows(self, cutoff: float, *, finished: bool, reply_to: str | None) -> list[sqlite3.Row]:
        with self.connection() as db:
            return db.execute(
                """SELECT letters.*, json_extract(channel.data, '$.binding.kind') AS source_kind
                   FROM letters LEFT JOIN channels AS channel ON channel.id = letters.source_channel AND channel.removed = 0
                   WHERE (done_at IS NULL OR done_at > :cutoff)
                   AND ((:reply IS NOT NULL AND source_channel IS NULL AND reply_to = :reply)
                     OR (:reply IS NULL AND (state = 'done') = :finished))
                   ORDER BY CASE WHEN state = 'done' THEN -done_at ELSE sequence END""",
                {"cutoff": cutoff, "finished": finished, "reply": reply_to},
            ).fetchall()

    def inbox_count(self, cutoff: float) -> int:
        with self.connection() as db:
            return db.execute("SELECT count(*) FROM letters WHERE done_at IS NULL OR done_at > ?", [cutoff]).fetchone()[0]

    def inbox_expiring(self, cutoff: float, new_cutoff: float) -> ExpiringLetters:
        with self.connection() as db:
            row = db.execute(
                "SELECT count(*) AS count, COALESCE(sum(size), 0) AS size FROM letters WHERE state = 'done' AND done_at > ? AND done_at <= ?",
                [cutoff, new_cutoff],
            ).fetchone()
        return ExpiringLetters(count=row["count"], size=row["size"])

    def inbox_move(self, selection: InboxSelection, destination: Mailbox | None, at: float) -> bool:
        params = {"id": selection.letter_id, "revision": selection.revision, "at": at}
        with self.connection() as db:
            if destination is None:
                return bool(db.execute(f"{RESET_LETTER}, waiting_since = :at WHERE {_MATCH_REVISION} AND state = 'taken'", params).rowcount)
            params |= {"guardian": destination.guardian or "", "key": destination.key}
            return bool(
                db.execute(
                    f"""{RESET_LETTER}, waiting_since = :at,
                   destination = json_set(destination, '$.guardian', :guardian), destination_key = :key,
                   reply_to = CASE WHEN source_channel IS NOT NULL THEN reply_to END, quoted_message_id = NULL, reply_session = NULL, authority = 'information', order_right = NULL
                   WHERE {_MATCH_REVISION} AND state IN ('new', 'taken') AND destination_key <> :key""",
                    params,
                ).rowcount
            )

    def inbox_delete(self, cutoff: float, *, selection: InboxSelection | None = None, oldest: float = 0, read_at: float = 0) -> list[str]:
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

    @staticmethod
    def _deleted_ids(db: sqlite3.Connection, sql: str, values: dict[str, str | float | None]) -> list[str]:
        return [row["letter_id"] for row in db.execute(sql, values)]
