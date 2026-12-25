import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from legion.services.post._attachment import Attachment
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._manifest import METADATA_LIMIT, Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._part import Part
from legion.services.post._program_keys import ProgramGrant, ProgramKeys
from legion.services.post._reader import Reader
from legion.services.post._receipts import RECEIPT_SECONDS
from legion.services.post._staged_pack import PackManifest, StagedPack, stage_pack
from legion.services.post._topic_catalog import (
    REPLACED,
    UNCONFIRMED,
    Addresses,
    TopicCatalog,
    queue_command,
    read_channel,
)
from legion.services.post._topic_data import (
    Channel,
    Command,
    Entry,
    FailedEmoji,
    Mode,
    ReadyEntry,
    Result,
    SavedTopic,
    SizeLimit,
)


RETRY_SECONDS = 5
SENT_AGAIN = "Sent again"
TEST_TEXT = "This is a test message from Legion."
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
    reader: Reader | None,
    repository: Path | None,
    at: float,
    *,
    manifest: Manifest,
    way_back: bool,
    message_id: str | None,
) -> None:
    db.execute(
        """INSERT INTO entries(id, channel, topic, pack, guardian, session, repository, purpose, text_id, way_back, epoch, needs_text, needs_files, created, due, message_id)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        [
            uuid4().hex,
            target.channel.id,
            target.topic.id or "",
            pack.id,
            reader.guardian if reader else None,
            reader.session if reader else None,
            str(repository) if repository is not None else None,
            target.topic.purpose,
            target.text_id,
            way_back,
            target.epoch,
            bool(manifest.text),
            bool(manifest.parts),
            at,
            at,
            message_id,
        ],
    )
    if reader is not None:
        db.execute("UPDATE topics SET last_session = ? WHERE channel = ? AND id = ?", [reader.session, target.channel.id, target.topic.id or ""])


@dataclass(frozen=True)
class OutgoingPack:
    manifest: Manifest
    open_part: Callable[[int, Part], Attachment]


class Outgoing:
    def __init__(self, index: MailIndex, files: PackFiles, catalog: TopicCatalog, clock: Callable[[], float]) -> None:
        self.index = index
        self.files = files
        self.catalog = catalog
        self.clock = clock
        # Entry ID and due time, so a short retry counts as a change.
        self.ready_entries: dict[str, set[ReadyEntry]] = {}

    @staticmethod
    def counts(db: sqlite3.Connection, guardian: str) -> dict[str, int]:
        rows = db.execute(
            """SELECT COALESCE(json_extract(result, '$.status'), 'failed') AS status, count(*) AS total
               FROM entries WHERE guardian = ? AND settled IS NOT NULL AND COALESCE(failure, '') NOT IN (?, ?) GROUP BY status""",
            [guardian, SENT_AGAIN, REPLACED],
        )
        return {row["status"]: row["total"] for row in rows if row["status"] in {"failed", "unconfirmed"}}

    @staticmethod
    def size_limits(db: sqlite3.Connection, guardian: str) -> list[SizeLimit]:
        rows = db.execute(
            """SELECT DISTINCT channel, json_extract(result, '$.max_bytes') AS max_bytes
               FROM entries WHERE guardian = ? AND settled IS NOT NULL AND failure IS NOT ?
               AND json_extract(result, '$.status') = 'failed' AND max_bytes IS NOT NULL ORDER BY channel, max_bytes""",
            [guardian, SENT_AGAIN],
        )
        return [SizeLimit(channel=row["channel"], max_bytes=row["max_bytes"]) for row in rows]

    @staticmethod
    def command_allowed(config: Channel | None, command: Command, topic: SavedTopic | None) -> bool:
        if config is None or config.mode not in config.capabilities.modes:
            return False
        if command.kind == "menu_update":
            return config.has_menu
        if command.kind == "mode_update":
            return len(config.capabilities.modes) == 2 and command.mode == config.mode
        return config.mode == "topics" and command.topic is not None and (command.kind == "topic_delete" or (topic is not None and command.name == topic.topic.name))

    @staticmethod
    def fail(db: sqlite3.Connection, entry_id: str, now: float, reason: str) -> None:
        # What the program already took may have arrived, so it is not called failed.
        db.execute(
            "UPDATE entries SET settled = ?, result = CASE WHEN handed THEN ? END, failure = ? WHERE id = ? AND settled IS NULL",
            [now, UNCONFIRMED, reason, entry_id],
        )

    def check(self, db: sqlite3.Connection, row: sqlite3.Row, at: float, target: SavedTopic | None, addresses: Addresses, config: Channel | None) -> bool:
        if row["created"] + RECEIPT_SECONDS <= at:
            self.fail(db, row["id"], row["created"] + RECEIPT_SECONDS, "Delivery time expired")
            return False
        if row["command"] is not None:
            if self.command_allowed(config, Command.model_validate_json(row["command"]), target):
                return True
            self.fail(db, row["id"], at, "The channel cannot carry this command")
            return False
        if row["purpose"] == "answer":
            # An answer to the menu goes back to its place, whatever that place is used for, while that is unchanged.
            if config is None or not config.has_menu or (target.epoch if target is not None else None) != row["epoch"]:
                self.fail(db, row["id"], at, "The channel cannot carry this message")
                return False
            return not row["topic"] or (target is not None and target.established)
        if target is None or not self.catalog.active(target):
            self.fail(db, row["id"], at, "The topic stopped")
            return False
        repository = Path(row["repository"]) if row["repository"] is not None else None
        matches = target.epoch == row["epoch"] if row["way_back"] else target.topic.purpose == row["purpose"] and target.text_id == row["text_id"] and target.topic.allows(row["guardian"], repository)
        if not matches:
            self.fail(db, row["id"], at, "The topic changed")
            return False
        capabilities = target.channel.capabilities.outgoing
        if (row["needs_text"] and "text" not in capabilities) or (row["needs_files"] and "files" not in capabilities) or (row["emoji"] is not None and "emojis" not in capabilities):
            self.fail(db, row["id"], at, "The channel cannot carry this message")
            return False
        return (not row["topic"] or target.established) and self.catalog.usable(
            target,
            addresses,
            row["guardian"],
            None if row["way_back"] else repository,
        )

    @staticmethod
    def view(row: sqlite3.Row, topic: SavedTopic | None) -> Entry:
        command = Command.model_validate_json(row["command"]) if row["command"] is not None else None
        result = Result.model_validate_json(row["result"]) if row["result"] is not None else None
        if result is None and row["failure"] is not None:
            result = Result(status="failed")
        return Entry(
            id=row["id"],
            topic=row["topic"] or None,
            kind="command" if command is not None else "reaction" if row["emoji"] is not None else "message",
            message=row["reacts_to"],
            emoji=row["emoji"],
            provider_topic=row["provider_id"] if command is not None else topic.provider_id if topic is not None else None,
            command=command,
            sender_session=row["session"],
            result=result,
            failure=row["failure"],
            at=row["settled"],
        )

    def ready(self, channel: str) -> list[Entry]:
        return self.read(channel)

    def entry(self, channel: str, entry_id: str, *, required: bool = False) -> Entry | None:
        item = next(iter(self.read(channel, entry_id=entry_id)), None)
        if item is None and required:
            raise PostError("Choose an entry offered to this channel", code="forbidden")
        return item

    def history(self, channel: str) -> list[Entry]:
        return self.read(channel, history=True)

    def read(self, channel: str, *, entry_id: str | None = None, history: bool = False) -> list[Entry]:
        addresses = self.catalog.addresses(channel)
        at = self.clock()
        with self.index.transaction() as db:
            topics = {item.topic.id or "": item for item in self.catalog.refresh(db, addresses, channel=channel)}
            config = self.catalog.channel(db, channel)
            rows = db.execute(
                """SELECT * FROM entries WHERE channel = :channel AND (:id IS NULL OR id = :id)
                   AND ((:history AND settled IS NOT NULL AND failure IS NOT :replaced AND failure IS NOT :again
                         AND (command IS NULL OR NOT EXISTS (SELECT 1 FROM entries AS newer WHERE newer.channel = entries.channel
                              AND newer.topic = entries.topic AND newer.menu = entries.menu AND newer.command IS NOT NULL AND newer.rowid > entries.rowid)))
                        OR (NOT :history AND settled IS NULL AND (:id IS NOT NULL OR due <= :at))) ORDER BY rowid""",
                {"channel": channel, "id": entry_id, "history": history, "at": at, "replaced": REPLACED, "again": SENT_AGAIN},
            ).fetchall()
            return [self.view(row, topics.get(row["topic"])) for row in rows if history or self.check(db, row, at, topics.get(row["topic"]), addresses, config)]

    def manifest(self, channel: str, entry_id: str) -> Manifest:
        manifest = self.pack(channel, entry_id).manifest
        self.hand_over(channel, entry_id)
        return manifest

    def pack(self, channel: str, entry_id: str, *, hand_over: bool = True) -> OutgoingPack:
        row = self.read_pack(channel, entry_id)
        pack_id = row["pack"]

        def open_part(index: int, part: Part) -> Attachment:
            attachment = self.files.open_part(pack_id, index, part)
            try:
                if hand_over:
                    self.hand_over(channel, entry_id)
            except PostError:
                attachment.stream.close()
                raise
            return attachment

        return OutgoingPack(self.files.manifest(pack_id, row["digest"]), open_part)

    @contextmanager
    def file(self, channel: str, entry_id: str, part_id: str) -> Iterator[BinaryIO]:
        with self.attachment(channel, entry_id, part_id).stream as stream:
            yield stream

    def attachment(self, channel: str, entry_id: str, part_id: str) -> Attachment:
        pack = self.pack(channel, entry_id)
        for index, part in enumerate(pack.manifest.parts):
            if part.part_id == part_id:
                return pack.open_part(index, part)
        raise PostError("Choose a file offered to this channel", code="forbidden")

    def read_pack(self, channel: str, entry_id: str) -> sqlite3.Row:
        if self.entry(channel, entry_id) is not None:
            with self.index.connection() as db:
                row = db.execute(
                    """SELECT pack, digest FROM entries JOIN outgoing_packs ON entries.pack = outgoing_packs.id
                       WHERE channel = ? AND entries.id = ? AND settled IS NULL""",
                    [channel, entry_id],
                ).fetchone()
            if row is not None:
                return row
        raise PostError("Choose an entry offered to this channel", code="forbidden")

    def interrupted(self, channel: str) -> None:
        # After a service interruption a handed message may already be there.
        with self.index.transaction() as db:
            for row in db.execute("SELECT id FROM entries WHERE channel = ? AND handed AND settled IS NULL", [channel]):
                self.fail(db, row["id"], self.clock(), "The connection ended during delivery")

    def hand_over(self, channel: str, entry_id: str) -> None:
        # From here on the program has the text or a file, so the message may arrive.
        with self.index.transaction() as db:
            if not db.execute("UPDATE entries SET handed = 1 WHERE channel = ? AND id = ? AND settled IS NULL", [channel, entry_id]).rowcount:
                raise PostError("Choose an entry offered to this channel", code="forbidden")

    def record(self, channel: str, entry_id: str, result: Result, *, grant: ProgramGrant | None = None) -> None:
        with self.index.transaction() as db:
            if grant is not None:
                ProgramKeys.check(db, grant)
            row = db.execute("SELECT * FROM entries WHERE channel = ? AND id = ?", [channel, entry_id]).fetchone()
            config = self.catalog.channel(db, channel)
            if row is None or config is None:
                raise PostError("Choose an entry offered to this channel", code="forbidden" if grant else "missing")
            previous = Result.model_validate_json(row["result"]) if row["result"] is not None else None
            command = Command.model_validate_json(row["command"]) if row["command"] is not None else None
            added = command is not None and command.kind == "topic_add" and result.status == "done"
            if row["settled"] is not None and not (
                (added and row["failure"] == REPLACED)
                or (previous is None and result.status in {"arrived", "unconfirmed"})
                or (previous is not None and previous.status == "unconfirmed" and result.status in {"arrived", "failed"})
            ):
                return
            at = self.clock()
            try:
                self.validate_result(row["pack"] is not None, result, topic_added=added)
                if config.binding and (any(len(value) > 256 for value in result.message_ids) or len(result.topic_id or "") > 256 or len(result.model_dump_json().encode()) > METADATA_LIMIT):
                    raise PostError("Result is too large")
            except PostError:
                if not config.binding:
                    raise
                result = Result(status="unconfirmed" if row["pack"] else "failed")
                added = False
            if result.status == "retry":
                if result == previous and at < row["due"]:
                    return
                due = at + RETRY_SECONDS if result.retry_at is None or result.retry_at <= at else result.retry_at
                db.execute("UPDATE entries SET due = ?, result = ?, handed = CASE WHEN ? THEN 0 ELSE handed END WHERE id = ?", [due, result.model_dump_json(), bool(config.binding), entry_id])
            else:
                if result.status in {"done", "arrived"}:
                    result = result.model_copy(update={"reason": None})
                failure = _RESULT_REASONS.get(result.reason) if result.reason is not None else None
                # "Sent again" stays on the original whatever the program reports late.
                db.execute(
                    "UPDATE entries SET result = ?, settled = ?, failure = CASE WHEN failure IS ? THEN failure ELSE ? END WHERE id = ?",
                    [result.model_dump_json(), at, SENT_AGAIN, failure, entry_id],
                )
                if added:
                    topic = row["topic"]
                    established = bool(
                        db.execute(
                            "UPDATE topics SET provider_id = ?, established = 1 WHERE channel = ? AND id = ? AND removed = 0 AND established = 0",
                            [result.topic_id, channel, topic],
                        ).rowcount
                    )
                    if established:
                        db.execute(
                            """UPDATE entries SET command = json_set(command, '$.kind', 'topic_update'), provider_id = ?
                               WHERE channel = ? AND topic = ? AND settled IS NULL AND json_extract(command, '$.kind') = 'topic_add'""",
                            [result.topic_id, channel, topic],
                        )
                    if result.topic_id is not None and config.mode == "topics" and self.catalog.topic(db, channel, topic) is None:
                        queue_command(db, channel, Command(kind="topic_delete", topic=topic), at, provider_id=result.topic_id)
                db.executemany(
                    """INSERT INTO message_ids(channel, topic, id, entry) VALUES (?, ?, ?, ?)
                       ON CONFLICT DO UPDATE SET entry = excluded.entry
                       WHERE (SELECT rowid FROM entries WHERE id = excluded.entry) >=
                             (SELECT rowid FROM entries WHERE id = message_ids.entry)""",
                    ((channel, row["topic"], identifier, entry_id) for identifier in result.message_ids),
                )
        self.catalog.signal(channel)

    @staticmethod
    def validate_result(message: bool, result: Result, *, topic_added: bool) -> None:
        if (
            (result.max_bytes is not None and result.status != "failed")
            or (message and result.status == "done")
            or (not message and (result.status in {"arrived", "unconfirmed"} or result.message_ids))
            or (result.status == "retry" and result.message_ids)
            or (result.topic_id is not None and not topic_added)
        ):
            raise PostError("Result does not fit this entry")

    def resend(self, channel: str, entry_id: str) -> None:
        addresses = self.catalog.addresses(channel)
        with self.index.transaction() as db:
            row = db.execute(
                """SELECT rowid, * FROM entries WHERE id = ? AND channel = ? AND settled IS NOT NULL AND failure IS NOT ?
                   AND emoji IS NULL AND ((result IS NULL AND failure != ?) OR json_extract(result, '$.status') = 'failed')""",
                [entry_id, channel, SENT_AGAIN, REPLACED],
            ).fetchone()
            if row is None:
                raise PostError("Only a failed message or change can be sent again", code="conflict")
            if row["command"] is None:
                self.repeat_message(db, row, addresses)
            else:
                self.repeat_command(db, row)
        self.catalog.signal(channel)

    def repeat_message(self, db: sqlite3.Connection, row: sqlite3.Row, addresses: Addresses) -> None:
        channel, entry_id, at = row["channel"], uuid4().hex, self.clock()
        topics = {item.topic.id or "": item for item in self.catalog.refresh(db, addresses, channel=channel)}
        # A new entry ID, so a program does not take the message for the one that failed.
        db.execute(
            """INSERT INTO entries(id, channel, topic, pack, guardian, session, repository, purpose, text_id, message_id, way_back, epoch, needs_text, needs_files, created, due)
               SELECT ?, channel, topic, pack, guardian, session, repository, purpose, text_id, message_id, way_back, epoch, needs_text, needs_files, ?, ?
               FROM entries WHERE id = ?""",
            [entry_id, at, at, row["id"]],
        )
        copy = db.execute("SELECT * FROM entries WHERE id = ?", [entry_id]).fetchone()
        self.check(db, copy, at, topics.get(row["topic"]), addresses, self.catalog.channel(db, channel))
        refused = db.execute("SELECT failure FROM entries WHERE id = ?", [entry_id]).fetchone()["failure"]
        if refused is not None:
            raise PostError(f"Not sent. {refused}", code="conflict")
        db.execute("UPDATE entries SET failure = ? WHERE id = ?", [SENT_AGAIN, row["id"]])

    def repeat_command(self, db: sqlite3.Connection, row: sqlite3.Row) -> None:
        channel = row["channel"]
        if db.execute(
            "SELECT 1 FROM entries WHERE channel = ? AND topic = ? AND menu = ? AND command IS NOT NULL AND rowid > ?",
            [channel, row["topic"], row["menu"], row["rowid"]],
        ).fetchone():
            raise PostError("Choose the latest failed command", code="conflict")
        command = Command.model_validate_json(row["command"])
        topic = self.catalog.topic(db, channel, command.topic)
        config = self.catalog.channel(db, channel)
        if config is None or not self.command_allowed(config, command, topic):
            raise PostError("The channel cannot carry this command")
        if command.kind == "menu_update":
            command = command.model_copy(update={"items": config.shown_menu})
        provider_id = row["provider_id"]
        if command.kind == "topic_add" and topic is not None and topic.established:
            command = command.model_copy(update={"kind": "topic_update"})
            provider_id = topic.provider_id
        queue_command(db, channel, command, self.clock(), provider_id=provider_id)

    def send_answer(self, channel: str, topic: str | None, epoch: str | None, text: str) -> None:
        # Queue Legion's own answer to a choice from the menu, for the place of the choice while it is unchanged.
        with stage_pack(self.files, PackManifest.prepare(Manifest(text=text))) as pack:
            pack.upload.complete()
            with self.index.transaction() as db:
                config = self.catalog.channel(db, channel)
                target = self.catalog.topic(db, channel, topic)
                if config is None or not config.has_menu or (target.epoch if target is not None else None) != epoch:
                    return
                self.files.publish(pack.folder, pack.id)
                db.execute("INSERT INTO outgoing_packs VALUES (?, ?)", [pack.id, pack.digest])
                at = self.clock()
                db.execute(
                    "INSERT INTO entries(id, channel, topic, pack, purpose, way_back, epoch, needs_text, needs_files, created, due) VALUES (?, ?, ?, ?, 'answer', 0, ?, 1, 0, ?, ?)",
                    [uuid4().hex, channel, topic or "", pack.id, epoch, at, at],
                )
        self.catalog.signal(channel)

    def send_test(self, channel: str, topic: str | None, mode: Mode) -> None:
        # Queue one test message for one place, the normal way out. None is the part outside the topics.
        manifest = Manifest(text=TEST_TEXT)
        addresses = self.catalog.addresses(channel)
        with stage_pack(self.files, PackManifest.prepare(manifest)) as pack:
            pack.upload.complete()
            with self.index.transaction() as db:
                config = self.catalog.channel(db, channel)
                if config is None:
                    raise PostError("This channel was deleted.", code="missing")
                target = next((item for item in self.catalog.refresh(db, addresses, channel=channel) if item.topic.id == topic), None)
                if (
                    config.mode != mode
                    or target is None
                    or target.topic.purpose not in {"talk", "follow"}
                    or not self.catalog.active(target)
                    or not self.catalog.usable(target, addresses)
                    or not carries(target.channel.capabilities.outgoing, manifest)
                ):
                    raise PostError("This place cannot receive a message any more.")
                self.files.publish(pack.folder, pack.id)
                db.execute("INSERT INTO outgoing_packs VALUES (?, ?)", [pack.id, pack.digest])
                # The way back checks only that the topic is unchanged, not who sends or about what.
                queue_message(db, target, pack, None, None, self.clock(), manifest=manifest, way_back=True, message_id=None)
        self.catalog.signal(channel)

    def failed_emojis(self, guardian: str, wait: float) -> list[FailedEmoji]:
        # The same entries that `counts` calls failed.
        with self.index.connection(wait=wait) as db:
            rows = db.execute(
                """SELECT letters.letter_id, entries.emoji, entries.failure AS reason FROM entries
                   LEFT JOIN letters ON letters.source_channel = entries.channel AND letters.message_id = entries.reacts_to
                   WHERE entries.guardian = ? AND entries.emoji IS NOT NULL AND entries.settled IS NOT NULL
                     AND COALESCE(entries.failure, '') != ? AND COALESCE(json_extract(entries.result, '$.status'), 'failed') = 'failed'
                   ORDER BY entries.settled DESC LIMIT 5""",
                [guardian, REPLACED],
            )
            return [FailedEmoji.model_validate(dict(row)) for row in rows]

    def pending(self, channel: str) -> list[Entry]:
        with self.index.connection() as db:
            return [self.view(row, None) for row in db.execute("SELECT * FROM entries WHERE channel = ? AND settled IS NULL ORDER BY rowid", [channel])]

    def maintain(self) -> None:
        at = self.clock()
        cutoff = at - RECEIPT_SECONDS
        addresses = self.catalog.addresses()
        ready: dict[str, set[ReadyEntry]] = {}
        with self.index.transaction() as db:
            topics = {(item.channel.id, item.topic.id or ""): item for item in self.catalog.refresh(db, addresses)}
            channels = {row["id"]: read_channel(row["data"]) for row in db.execute("SELECT id, data FROM channels WHERE removed = 0")}
            for row in db.execute("SELECT * FROM entries WHERE settled IS NULL").fetchall():
                channel = row["channel"]
                if self.check(db, row, at, topics.get((channel, row["topic"])), addresses, channels.get(channel)) and row["due"] <= at:
                    ready.setdefault(channel, set()).add(ReadyEntry(row["id"], row["due"]))
            db.execute("DELETE FROM message_ids WHERE entry IN (SELECT id FROM entries WHERE settled <= ?)", [cutoff])
            db.execute("DELETE FROM sends WHERE saved_at <= ?", [cutoff])
            db.execute("DELETE FROM entries WHERE settled <= ?", [cutoff])
            packs = db.execute("SELECT id FROM outgoing_packs WHERE NOT EXISTS (SELECT 1 FROM entries WHERE pack = outgoing_packs.id)").fetchall()
            for row in packs:
                pack = row["id"]
                with suppress(OSError, PostError):
                    self.files.discard(pack)
                    db.execute("DELETE FROM outgoing_packs WHERE id = ?", [pack])
        previous = self.ready_entries
        self.ready_entries = ready
        for channel in ready.keys() | previous.keys():
            if ready.get(channel) != previous.get(channel):
                self.catalog.signal(channel)
