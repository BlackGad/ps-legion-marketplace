import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from legion.services.post._entries import Entries, NewEntry
from legion.services.post._entry_view import view
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, read_channel
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._receipts import RECEIPT_SECONDS
from legion.services.post._saved_topic import Addresses, SavedTopic
from legion.services.post._staged_pack import PackManifest, stage_pack
from legion.services.post._topic_data import (
    Channel,
    Command,
    Entry,
    Mode,
    ReadyEntry,
)
from legion.services.post._topics import Topics

TEST_TEXT = "This is a test message from Legion."


def carries(capabilities: frozenset[str], *, needs_text: bool, needs_files: bool) -> bool:
    return (not needs_text or "text" in capabilities) and (not needs_files or "files" in capabilities)


@dataclass(eq=False)
class Queue:
    index: MailIndex
    files: PackFiles
    topics: Topics
    clock: Callable[[], float]
    entries: Entries
    # Entry ID and due time, so a short retry counts as a change.
    _ready_entries: dict[str, set[ReadyEntry]] = field(default_factory=dict, init=False)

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
            command = Command.model_validate_json(row["command"])
            if command.kind == "topic_delete" and config is not None and config.mode == "simple" and "topics" in config.capabilities.modes:
                return False
            if self.command_allowed(config, command, target):
                return True
            self.entries.fail(db, row["id"], at, "command_unsupported")
            return False
        if target is not None and target.resting:
            return False
        if row["kind"] == "answer":
            # An answer to the menu goes back to its place, whatever that place is used for, while that is unchanged.
            if config is None or not config.has_menu or (target.epoch if target is not None else None) != row["epoch"]:
                self.entries.fail(db, row["id"], at, "message_unsupported")
                return False
            return not row["topic"] or (target is not None and target.established)
        if target is None or not target.active:
            self.entries.fail(db, row["id"], at, "topic_stopped")
            return False
        repository = Path(row["repository"]) if row["repository"] is not None else None
        follows_epoch = row["kind"] in {"reply", "reaction", "test"}
        matches = target.epoch == row["epoch"] if follows_epoch else target.topic.purpose == row["purpose"] and target.text_id == row["text_id"] and target.topic.allows(row["guardian"], repository)
        if not matches:
            self.entries.fail(db, row["id"], at, "topic_changed")
            return False
        capabilities = target.channel.capabilities.outgoing
        if not carries(capabilities, needs_text=bool(row["needs_text"]), needs_files=bool(row["needs_files"])) or (row["kind"] == "reaction" and "emojis" not in capabilities):
            self.entries.fail(db, row["id"], at, "message_unsupported")
            return False
        return (not row["topic"] or target.established) and target.usable(addresses, row["guardian"], None if follows_epoch else repository)

    def ready(self, channel: str) -> list[Entry]:
        return self._read(channel)

    def entry(self, channel: str, entry_id: str, *, required: bool = False) -> Entry | None:
        item = next(iter(self._read(channel, entry_id=entry_id)), None)
        if item is None and required:
            raise PostError("Choose an entry offered to this channel", code="forbidden")
        return item

    def _read(self, channel: str, *, entry_id: str | None = None) -> list[Entry]:
        addresses = self.topics.addresses(channel)
        at = self.clock()
        with self.index.transaction() as db:
            topics = {item.topic.id or "": item for item in self.topics.refresh(db, addresses, channel=channel)}
            config = read_channel(db, channel)
            rows = db.execute(
                """SELECT * FROM entries WHERE channel = :channel AND (:id IS NULL OR id = :id)
                   AND settled IS NULL AND (:id IS NOT NULL OR due <= :at) ORDER BY rowid""",
                {"channel": channel, "id": entry_id, "at": at},
            ).fetchall()
            return [view(row, topics.get(row["topic"])) for row in rows if self.check(db, row, at, topics.get(row["topic"]), addresses, config)]

    def send_answer(self, channel: str, topic: str | None, epoch: str | None, text: str) -> None:
        # Queue Legion's own answer to a choice from the menu, for the place of the choice while it is unchanged.
        with stage_pack(self.files, PackManifest.prepare(Manifest(text=text))) as pack:
            pack.upload.complete()
            with self.index.transaction() as db:
                config = read_channel(db, channel)
                target = self.topics.topic(db, channel, topic)
                if config is None or not config.has_menu or (target.epoch if target is not None else None) != epoch:
                    return
                self.files.publish(pack.folder, pack.id)
                db.execute("INSERT INTO outgoing_packs VALUES (?, ?)", [pack.id, pack.digest])
                self.entries.insert(
                    db,
                    NewEntry(kind="answer", channel=channel, topic=topic or "", pack=pack.id, epoch=epoch, needs_text=True, at=self.clock()),
                )
        self.entries.signal(channel)

    def send_test(self, channel: str, topic: str | None, mode: Mode) -> None:
        # Queue one test message for one place, the normal way out. None is the part outside the topics.
        manifest = Manifest(text=TEST_TEXT)
        addresses = self.topics.addresses(channel)
        with stage_pack(self.files, PackManifest.prepare(manifest)) as pack:
            pack.upload.complete()
            with self.index.transaction() as db:
                config = read_channel(db, channel)
                if config is None:
                    raise PostError("This channel was deleted.", code="missing")
                target = next((item for item in self.topics.refresh(db, addresses, channel=channel) if item.topic.id == topic), None)
                if config.mode != mode or target is None or not target.topic.receives_text(target.channel, stopped=not target.active) or not target.usable(addresses):
                    raise PostError("This place cannot receive a message any more.")
                self.files.publish(pack.folder, pack.id)
                db.execute("INSERT INTO outgoing_packs VALUES (?, ?)", [pack.id, pack.digest])
                self.entries.insert(
                    db,
                    NewEntry(kind="test", channel=channel, topic=topic or "", pack=pack.id, epoch=target.epoch, needs_text=True, at=self.clock()),
                )
        self.entries.signal(channel)

    def pending(self, channel: str) -> list[Entry]:
        with self.index.connection() as db:
            return [view(row, None) for row in db.execute("SELECT * FROM entries WHERE channel = ? AND settled IS NULL ORDER BY rowid", [channel])]

    def commands_waiting(self, entries: list[str]) -> bool:
        with self.index.connection() as db:
            return db.execute("SELECT 1 FROM entries WHERE id IN (SELECT value FROM json_each(?)) AND settled IS NULL AND outcome = 'pending' LIMIT 1", [json.dumps(entries)]).fetchone() is not None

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
            self.entries.signal(channel)
        return bool(rows)

    def maintain(self) -> None:
        at = self.clock()
        cutoff = at - RECEIPT_SECONDS
        addresses = self.topics.addresses()
        ready: dict[str, set[ReadyEntry]] = {}
        with self.index.transaction() as db:
            topics = {(item.channel.id, item.topic.id or ""): item for item in self.topics.refresh(db, addresses)}
            channels = {row["id"]: Channel.model_validate_json(row["data"]) for row in db.execute("SELECT id, data FROM channels WHERE removed = 0")}
            for row in db.execute("SELECT * FROM entries WHERE settled IS NULL").fetchall():
                channel = row["channel"]
                if self.check(db, row, at, topics.get((channel, row["topic"])), addresses, channels.get(channel)) and row["due"] <= at:
                    ready.setdefault(channel, set()).add(ReadyEntry(row["id"], row["due"]))
            db.execute("DELETE FROM message_ids WHERE entry IN (SELECT id FROM entries WHERE settled <= ?)", [cutoff])
            db.execute("DELETE FROM entries WHERE settled <= ?", [cutoff])
            packs = db.execute("DELETE FROM outgoing_packs WHERE NOT EXISTS (SELECT 1 FROM entries WHERE pack = outgoing_packs.id) RETURNING id").fetchall()
        self.files.release(row["id"] for row in packs)
        previous = self._ready_entries
        self._ready_entries = ready
        for channel in ready.keys() | previous.keys():
            if ready.get(channel) != previous.get(channel):
                self.entries.signal(channel)
