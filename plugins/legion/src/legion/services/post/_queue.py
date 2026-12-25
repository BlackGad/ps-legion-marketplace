import sqlite3
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from legion.services.post._entries import Entries, NewEntry
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._receipts import RECEIPT_SECONDS
from legion.services.post._staged_pack import PackManifest, stage_pack
from legion.services.post._topic_catalog import (
    Addresses,
    TopicCatalog,
)
from legion.services.post._topic_data import (
    Channel,
    Command,
    Entry,
    Mode,
    ReadyEntry,
    SavedTopic,
)

TEST_TEXT = "This is a test message from Legion."


def carries(capabilities: frozenset[str], manifest: Manifest) -> bool:
    return (not manifest.text or "text" in capabilities) and (not manifest.parts or "files" in capabilities)


class Queue:
    def __init__(self, index: MailIndex, files: PackFiles, catalog: TopicCatalog, clock: Callable[[], float], entries: Entries) -> None:
        self.index = index
        self.files = files
        self.catalog = catalog
        self.clock = clock
        self.entries = entries
        # Entry ID and due time, so a short retry counts as a change.
        self._ready_entries: dict[str, set[ReadyEntry]] = {}

    @staticmethod
    def command_allowed(config: Channel | None, command: Command, topic: SavedTopic | None) -> bool:
        if config is None or config.mode not in config.capabilities.modes:
            return False
        if command.kind == "menu_update":
            return config.has_menu
        if command.kind == "mode_update":
            return len(config.capabilities.modes) == 2 and command.mode == config.mode
        return config.mode == "topics" and command.topic is not None and (command.kind == "topic_delete" or (topic is not None and command.name == topic.topic.name))

    def check(self, db: sqlite3.Connection, row: sqlite3.Row, at: float, target: SavedTopic | None, addresses: Addresses, config: Channel | None) -> bool:
        if row["created"] + RECEIPT_SECONDS <= at:
            self.entries.fail(db, row["id"], row["created"] + RECEIPT_SECONDS, "expired")
            return False
        if row["kind"] == "command":
            if self.command_allowed(config, Command.model_validate_json(row["command"]), target):
                return True
            self.entries.fail(db, row["id"], at, "command_unsupported")
            return False
        if row["kind"] == "answer":
            # An answer to the menu goes back to its place, whatever that place is used for, while that is unchanged.
            if config is None or not config.has_menu or (target.epoch if target is not None else None) != row["epoch"]:
                self.entries.fail(db, row["id"], at, "message_unsupported")
                return False
            return not row["topic"] or (target is not None and target.established)
        if target is None or not self.catalog.active(target):
            self.entries.fail(db, row["id"], at, "topic_stopped")
            return False
        repository = Path(row["repository"]) if row["repository"] is not None else None
        follows_epoch = row["kind"] in {"reply", "reaction", "test"}
        matches = target.epoch == row["epoch"] if follows_epoch else target.topic.purpose == row["purpose"] and target.text_id == row["text_id"] and target.topic.allows(row["guardian"], repository)
        if not matches:
            self.entries.fail(db, row["id"], at, "topic_changed")
            return False
        capabilities = target.channel.capabilities.outgoing
        if (row["needs_text"] and "text" not in capabilities) or (row["needs_files"] and "files" not in capabilities) or (row["kind"] == "reaction" and "emojis" not in capabilities):
            self.entries.fail(db, row["id"], at, "message_unsupported")
            return False
        return (not row["topic"] or target.established) and self.catalog.usable(
            target,
            addresses,
            row["guardian"],
            None if follows_epoch else repository,
        )

    def ready(self, channel: str) -> list[Entry]:
        return self._read(channel)

    def entry(self, channel: str, entry_id: str, *, required: bool = False) -> Entry | None:
        item = next(iter(self._read(channel, entry_id=entry_id)), None)
        if item is None and required:
            raise PostError("Choose an entry offered to this channel", code="forbidden")
        return item

    def _read(self, channel: str, *, entry_id: str | None = None) -> list[Entry]:
        addresses = self.catalog.addresses(channel)
        at = self.clock()
        with self.index.transaction() as db:
            topics = {item.topic.id or "": item for item in self.catalog.refresh(db, addresses, channel=channel)}
            config = self.catalog.channel(db, channel)
            rows = db.execute(
                """SELECT * FROM entries WHERE channel = :channel AND (:id IS NULL OR id = :id)
                   AND settled IS NULL AND (:id IS NOT NULL OR due <= :at) ORDER BY rowid""",
                {"channel": channel, "id": entry_id, "at": at},
            ).fetchall()
            return [self.entries.view(row, topics.get(row["topic"])) for row in rows if self.check(db, row, at, topics.get(row["topic"]), addresses, config)]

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
                self.entries.insert(
                    db,
                    NewEntry(kind="answer", channel=channel, topic=topic or "", pack=pack.id, epoch=epoch, needs_text=True, at=self.clock()),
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
                self.entries.insert(
                    db,
                    NewEntry(kind="test", channel=channel, topic=topic or "", pack=pack.id, epoch=target.epoch, needs_text=True, at=self.clock()),
                )
        self.catalog.signal(channel)

    def pending(self, channel: str) -> list[Entry]:
        with self.index.connection() as db:
            return [self.entries.view(row, None) for row in db.execute("SELECT * FROM entries WHERE channel = ? AND settled IS NULL ORDER BY rowid", [channel])]

    def waiting_count(self, read_at: float) -> int:
        with self.index.connection() as db:
            return db.execute("SELECT count(*) FROM post_update_outgoing WHERE created <= ?", [read_at]).fetchone()[0]

    def discard_waiting(self, read_at: float) -> bool:
        with self.index.transaction() as db:
            rows = db.execute(
                """UPDATE entries SET outcome = CASE WHEN handed THEN 'unconfirmed' ELSE 'failed' END,
                       settled = ?, result_data = NULL, failure_code = 'discarded'
                   WHERE id IN (SELECT id FROM post_update_outgoing WHERE created <= ?) RETURNING channel""",
                [self.clock(), read_at],
            ).fetchall()
        for channel in {row["channel"] for row in rows}:
            self.catalog.signal(channel)
        return bool(rows)

    def maintain(self) -> None:
        at = self.clock()
        cutoff = at - RECEIPT_SECONDS
        addresses = self.catalog.addresses()
        ready: dict[str, set[ReadyEntry]] = {}
        with self.index.transaction() as db:
            topics = {(item.channel.id, item.topic.id or ""): item for item in self.catalog.refresh(db, addresses)}
            channels = {row["id"]: Channel.model_validate_json(row["data"]) for row in db.execute("SELECT id, data FROM channels WHERE removed = 0")}
            for row in db.execute("SELECT * FROM entries WHERE settled IS NULL").fetchall():
                channel = row["channel"]
                if self.check(db, row, at, topics.get((channel, row["topic"])), addresses, channels.get(channel)) and row["due"] <= at:
                    ready.setdefault(channel, set()).add(ReadyEntry(row["id"], row["due"]))
            db.execute("DELETE FROM message_ids WHERE entry IN (SELECT id FROM entries WHERE settled <= ?)", [cutoff])
            db.execute("DELETE FROM entries WHERE settled <= ?", [cutoff])
            packs = db.execute("SELECT id FROM outgoing_packs WHERE NOT EXISTS (SELECT 1 FROM entries WHERE pack = outgoing_packs.id)").fetchall()
            for row in packs:
                pack = row["id"]
                with suppress(OSError, PostError):
                    self.files.discard(pack)
                    db.execute("DELETE FROM outgoing_packs WHERE id = ?", [pack])
        previous = self._ready_entries
        self._ready_entries = ready
        for channel in ready.keys() | previous.keys():
            if ready.get(channel) != previous.get(channel):
                self.catalog.signal(channel)
