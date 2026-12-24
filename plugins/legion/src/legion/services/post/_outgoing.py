import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._reader import Reader
from legion.services.post._staged_pack import StagedPack
from legion.services.post._topic_catalog import TopicCatalog, queue_command
from legion.services.post._topic_data import (
    Command,
    Entry,
    Result,
    SavedTopic,
)


KEEP_SECONDS = 3 * 24 * 60 * 60
RETRY_SECONDS = 5
_RESULT_REASONS = {
    "unavailable": "The channel is unavailable",
    "unsupported": "The channel does not support this entry",
    "too_large": "The entry exceeds the channel's size limit",
    "rejected": "The channel rejected the entry",
}


def carries(capabilities: frozenset[str], manifest: Manifest) -> bool:
    return (not manifest.text or "text" in capabilities) and (not manifest.parts or "files" in capabilities)


def queue_message(
    db: sqlite3.Connection,
    target: SavedTopic,
    pack: StagedPack,
    reader: Reader,
    repository: Path | None,
    at: float,
    *,
    manifest: Manifest,
    way_back: bool,
) -> None:
    db.execute(
        """INSERT INTO entries(id, channel, topic, pack, guardian, session, repository, purpose, text_id, way_back, epoch, needs_text, needs_files, created, due)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            uuid4().hex,
            target.channel.id,
            target.topic.id or "",
            pack.id,
            reader.guardian,
            reader.session,
            str(repository) if repository is not None else None,
            target.topic.purpose,
            target.text_id,
            target.epoch if way_back else None,
            target.epoch,
            bool(manifest.text),
            bool(manifest.parts),
            at,
            at,
        ],
    )
    db.execute("UPDATE topics SET last_session = ? WHERE channel = ? AND id = ?", [reader.session, target.channel.id, target.topic.id or ""])


class Outgoing:
    def __init__(self, index: MailIndex, files: PackFiles, catalog: TopicCatalog, clock: Callable[[], float]) -> None:
        self.index = index
        self.files = files
        self.catalog = catalog
        self.clock = clock

    @staticmethod
    def counts(db: sqlite3.Connection, guardian: str) -> dict[str, int]:
        counts = {"failed": 0, "unconfirmed": 0}
        rows = db.execute("SELECT result FROM entries WHERE guardian = ? AND settled IS NOT NULL", [guardian])
        for row in rows:
            status = Result.model_validate_json(row["result"]).status
            if status in counts:
                counts[status] += 1
        return counts

    def command(self, channel: str, command: Command) -> None:
        with self.index.transaction() as db:
            if not self.command_allowed(db, channel, command):
                raise PostError("The channel cannot carry this command")
            queue_command(db, channel, command, self.clock())

    def command_allowed(self, db: sqlite3.Connection, channel: str, command: Command) -> bool:
        config = self.catalog.channel(db, channel)
        if config is None or config.mode not in config.capabilities.modes:
            return False
        if command.kind == "mode_update":
            return len(config.capabilities.modes) == 2 and command.mode == config.mode
        if command.kind == "menu_update":
            return "menu" in config.capabilities.incoming and "text" in config.capabilities.outgoing
        return config.mode == "topics" and command.topic is not None

    @staticmethod
    def fail(db: sqlite3.Connection, entry_id: str, now: float, reason: str) -> None:
        db.execute(
            "UPDATE entries SET settled = ?, result = ?, failure = ? WHERE id = ? AND settled IS NULL",
            [now, Result(status="failed").model_dump_json(), reason, entry_id],
        )

    def check(self, db: sqlite3.Connection, row: sqlite3.Row, at: float) -> bool:
        if row["settled"] is not None:
            return False
        if row["created"] + KEEP_SECONDS <= at:
            self.fail(db, row["id"], row["created"] + KEEP_SECONDS, "Delivery time expired")
            return False
        if row["command"] is not None:
            if self.command_allowed(db, row["channel"], Command.model_validate_json(row["command"])):
                return True
            self.fail(db, row["id"], at, "The channel cannot carry this command")
            return False
        target = self.catalog.topic(db, row["channel"], row["topic"] or None)
        if target is None or not self.catalog.active(target):
            self.fail(db, row["id"], at, "The topic stopped")
            return False
        repository = Path(row["repository"]) if row["repository"] is not None else None
        matches = (
            target.epoch == row["way_back"]
            if row["way_back"] is not None
            else target.topic.purpose == row["purpose"] and target.text_id == row["text_id"] and target.allows(row["guardian"], repository)
        )
        if not matches:
            self.fail(db, row["id"], at, "The topic changed")
            return False
        capabilities = target.channel.capabilities.outgoing
        if (row["needs_text"] and "text" not in capabilities) or (row["needs_files"] and "files" not in capabilities):
            self.fail(db, row["id"], at, "The channel cannot carry this message")
            return False
        if row["topic"]:
            established = db.execute("SELECT established FROM topics WHERE channel = ? AND id = ?", [row["channel"], row["topic"]]).fetchone()
            if not established["established"]:
                return False
        return True

    @staticmethod
    def view(db: sqlite3.Connection, row: sqlite3.Row) -> Entry:
        topic = db.execute("SELECT provider_id FROM topics WHERE channel = ? AND id = ?", [row["channel"], row["topic"]]).fetchone()
        command = Command.model_validate_json(row["command"]) if row["command"] is not None else None
        return Entry(
            id=row["id"],
            topic=row["topic"] or None,
            kind="message" if command is None else "command",
            provider_topic=topic["provider_id"] if topic is not None else None,
            command=command,
            sender_session=row["session"],
            result=Result.model_validate_json(row["result"]) if row["result"] is not None else None,
            failure=row["failure"],
        )

    def ready(self, channel: str) -> list[Entry]:
        with self.index.transaction() as db:
            at = self.clock()
            self.catalog.refresh(db)
            rows = db.execute(
                "SELECT * FROM entries WHERE channel = ? AND settled IS NULL AND due <= ? ORDER BY rowid",
                [channel, at],
            ).fetchall()
            return [self.view(db, row) for row in rows if self.check(db, row, at)]

    def entry(self, channel: str, entry_id: str) -> Entry | None:
        with self.index.transaction() as db:
            row = db.execute("SELECT * FROM entries WHERE channel = ? AND id = ?", [channel, entry_id]).fetchone()
            now = self.clock()
            self.catalog.refresh(db)
            if row is not None and row["due"] <= now and self.check(db, row, now):
                return self.view(db, row)
            return None

    def history(self, channel: str) -> list[Entry]:
        with self.index.connection() as db:
            rows = db.execute("SELECT * FROM entries WHERE channel = ? AND settled IS NOT NULL AND result IS NOT NULL ORDER BY rowid", [channel])
            return [self.view(db, row) for row in rows]

    def pack_manifest(self, db: sqlite3.Connection, pack: str) -> Manifest:
        digest = db.execute("SELECT digest FROM outgoing_packs WHERE id = ?", [pack]).fetchone()
        if digest is None:
            raise PostError("Outgoing message not found", code="missing")
        return self.files.manifest(pack, digest["digest"])

    def readable(self, db: sqlite3.Connection, channel: str, entry_id: str) -> sqlite3.Row | None:
        self.catalog.refresh(db)
        row = db.execute("SELECT * FROM entries WHERE channel = ? AND id = ? AND pack IS NOT NULL", [channel, entry_id]).fetchone()
        now = self.clock()
        if row is not None and row["due"] <= now and self.check(db, row, now):
            return row
        return None

    def manifest(self, channel: str, entry_id: str) -> Manifest:
        with self.index.transaction() as db:
            row = self.readable(db, channel, entry_id)
            if row is not None:
                return self.pack_manifest(db, row["pack"])
        raise PostError("Outgoing message not found", code="missing")

    @contextmanager
    def file(self, channel: str, entry_id: str, part_id: str) -> Iterator[BinaryIO]:
        attachment = None
        with self.index.transaction() as db:
            row = self.readable(db, channel, entry_id)
            if row is not None:
                attachment = self.files.attachment(row["pack"], self.pack_manifest(db, row["pack"]), part_id)
        if attachment is None:
            raise PostError("Outgoing message not found", code="missing")
        with attachment.stream as stream:
            yield stream

    def record(self, channel: str, entry_id: str, result: Result) -> None:
        with self.index.transaction() as db:
            row = db.execute("SELECT * FROM entries WHERE channel = ? AND id = ?", [channel, entry_id]).fetchone()
            if row is None or self.catalog.channel(db, channel) is None:
                raise PostError("Outgoing entry not found", code="missing")
            previous = Result.model_validate_json(row["result"]) if row["result"] is not None else None
            if row["settled"] is not None and (previous is None or previous.status != "unconfirmed" or result.status not in {"arrived", "failed"}):
                return
            at = self.clock()
            if row["settled"] is None and row["created"] + KEEP_SECONDS <= at:
                self.fail(db, entry_id, row["created"] + KEEP_SECONDS, "Delivery time expired")
                return
            self.validate_result(row, result)
            if result.status == "retry":
                due = at + RETRY_SECONDS if result.retry_at is None or result.retry_at <= at else result.retry_at
                db.execute("UPDATE entries SET due = ?, result = ? WHERE id = ?", [due, result.model_dump_json(), entry_id])
                return
            failure = _RESULT_REASONS.get(result.reason) if result.reason is not None else None
            db.execute("UPDATE entries SET result = ?, settled = ?, failure = ? WHERE id = ?", [result.model_dump_json(), at, failure, entry_id])
            if result.status == "done" and row["command"] is not None and Command.model_validate_json(row["command"]).kind == "topic_add":
                db.execute(
                    "UPDATE topics SET provider_id = ?, established = 1 WHERE channel = ? AND id = ?",
                    [result.topic_id, channel, row["topic"]],
                )
            for message_id in result.message_ids:
                existing = db.execute(
                    "SELECT entry FROM message_ids WHERE channel = ? AND topic = ? AND id = ?",
                    [channel, row["topic"], message_id],
                ).fetchone()
                if existing is not None and existing["entry"] != entry_id:
                    raise PostError("The channel already used this message ID in the topic", code="conflict")
                db.execute(
                    "INSERT INTO message_ids(channel, topic, id, entry, epoch) VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    [channel, row["topic"], message_id, entry_id, row["epoch"]],
                )

    @staticmethod
    def validate_result(row: sqlite3.Row, result: Result) -> None:
        message = row["pack"] is not None
        if (
            (message and result.status == "done")
            or (not message and (result.status in {"arrived", "unconfirmed"} or result.message_ids))
            or (result.status == "retry" and result.message_ids)
            or (result.status == "arrived" and not result.message_ids)
            or (result.topic_id is not None and (result.status != "done" or row["command"] is None or Command.model_validate_json(row["command"]).kind != "topic_add"))
        ):
            raise PostError("Result does not fit this entry")

    def maintain(self) -> None:
        at = self.clock()
        cutoff = at - KEEP_SECONDS
        with self.index.transaction() as db:
            self.catalog.refresh(db)
            for row in db.execute("SELECT * FROM entries WHERE settled IS NULL").fetchall():
                self.check(db, row, at)
            db.execute("DELETE FROM entries WHERE settled <= ?", [cutoff])
            db.execute(
                """DELETE FROM outside_receipts WHERE saved_at <= ? AND NOT EXISTS (
                    SELECT 1 FROM letters WHERE letter_id = json_extract(outside_receipts.receipt, '$.letter_id')
                )""",
                [cutoff],
            )
            db.execute(
                """DELETE FROM message_ids WHERE NOT EXISTS (
                    SELECT 1 FROM topics WHERE channel = message_ids.channel AND id = message_ids.topic
                    AND epoch = message_ids.epoch AND removed = 0
                )"""
            )
            packs = db.execute("SELECT id FROM outgoing_packs WHERE NOT EXISTS (SELECT 1 FROM entries WHERE pack = outgoing_packs.id)").fetchall()
            for row in packs:
                pack = row["id"]
                with suppress(OSError, PostError):
                    if db.execute("SELECT 1 FROM letters WHERE letter_id = ?", [pack]).fetchone() is None:
                        self.files.discard(pack)
                    db.execute("DELETE FROM outgoing_packs WHERE id = ?", [pack])
