import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from hashlib import sha256
from pathlib import Path
from typing import TypedDict

from legion.core._home import resolve_directory
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, held_letter
from legion.services.post._manifest import Manifest
from legion.services.post._outgoing import (
    KEEP_SECONDS,
    Outgoing,
    carries,
    queue_message,
)
from legion.services.post._pack_files import PackFiles
from legion.services.post._reader import Reader
from legion.services.post._staged_pack import PackManifest, StagedPack, stage_pack
from legion.services.post._submission import Submission
from legion.services.post._topic_catalog import Addresses, TopicCatalog
from legion.services.post._topic_data import (
    Filters,
    FilterText,
    Message,
    SavedTopic,
    SendReceipt,
    SkippedTopic,
)


def fingerprint(*values: str | None) -> str:
    return sha256(json.dumps(values, ensure_ascii=True).encode()).hexdigest()


class ReceiptCounts(TypedDict):
    failed: int
    unconfirmed: int


class TopicPost:
    def __init__(self, index: MailIndex, files: PackFiles, catalog: TopicCatalog, clock: Callable[[], float], outgoing: Outgoing) -> None:
        self.index = index
        self.files = files
        self.catalog = catalog
        self.clock = clock
        self.outgoing = outgoing

    # Only reads, so a session's context never holds up a writer.
    def preview(self, reader: Reader, place: Path | None, wait: float) -> Filters:
        repository = self.catalog.repository(place)
        addresses = self.catalog.addresses()
        with self.index.connection(wait=wait) as db:
            return self.current(db, reader, repository, self.reachable(self.catalog.topics(db), addresses, reader, repository))

    def filters(self, reader: Reader, place: Path | None) -> Filters:
        repository = self.catalog.repository(place)
        addresses = self.catalog.addresses()
        with self.index.transaction() as db:
            topics = self.catalog.refresh(db, addresses)
            return self.current(db, reader, repository, self.reachable(topics, addresses, reader, repository))

    def reachable(self, topics: list[SavedTopic], addresses: Addresses, reader: Reader, repository: Path | None) -> list[SavedTopic]:
        return [
            item
            for item in topics
            if item.topic.purpose in {"talk", "follow"} and item.allows(reader.guardian, repository) and self.catalog.active(item) and self.catalog.usable(item, addresses, reader.guardian, repository)
        ]

    def current(self, db: sqlite3.Connection, reader: Reader, repository: Path | None, topics: list[SavedTopic]) -> Filters:
        return Filters(
            version=fingerprint(reader.guardian, os.path.normcase(str(repository)) if repository is not None else None, *(item.revision for item in topics)),
            texts=[FilterText(id=item.text_id, text=item.topic.what_to_send) for item in topics if item.text_id is not None and item.topic.what_to_send is not None],
            **self.outgoing.counts(db, reader.guardian),
        )

    @contextmanager
    def send(self, reader: Reader, message: Message, manifest: Manifest) -> Iterator[Submission[SendReceipt]]:
        if not message.id.strip() or not message.id.isprintable():
            raise PostError("Post needs a valid message ID")
        with stage_pack(self.files, PackManifest.prepare(manifest)) as pack:
            submission = Submission[SendReceipt](pack.upload)
            yield submission
            pack.upload.complete()
            submission.receipt = self.accept(reader, message, manifest, pack)

    def accept(self, reader: Reader, message: Message, manifest: Manifest, pack: StagedPack) -> SendReceipt:
        path = message.repository
        if path is not None:
            with suppress(OSError, RuntimeError, ValueError):
                path = resolve_directory(path) if path.is_absolute() else path
        digest = fingerprint(os.path.normcase(str(path)) if path is not None else None, message.reply_to, pack.digest)
        cutoff = self.clock() - KEEP_SECONDS
        with self.index.connection() as db:
            if prior := self.repeat(db, reader, message.id, digest, cutoff):
                return prior
        repository = self.catalog.repository(message.repository)
        addresses = self.catalog.addresses()
        with self.index.transaction() as db:
            if prior := self.repeat(db, reader, message.id, digest, cutoff):
                return prior
            topics = self.catalog.refresh(db, addresses)
            reachable = self.reachable(topics, addresses, reader, repository)
            current = self.current(db, reader, repository, reachable)
            counts: ReceiptCounts = {"failed": current.failed, "unconfirmed": current.unconfirmed}
            if message.version != current.version or not message.text_ids.issubset({text.id for text in current.texts}):
                if message.reply_to is None:
                    answer = "Nothing sent. Judge again by this list and send with its version, or stop if your reason to send is gone."
                else:
                    answer = "Nothing sent. Retry answer with the same letter_id, message_id and content."
                return SendReceipt(message_id=message.id, status="current", current=current, answer=answer, **counts)
            route = None
            if message.reply_to is not None:
                route = self.way_back(db, reader, message.reply_to, addresses)
                if route is None:
                    return SendReceipt(message_id=message.id, status="no_way_back", answer="This letter has no way back through a topic.", **counts)
                if not carries(route.channel.capabilities.outgoing, manifest):
                    return SendReceipt(message_id=message.id, status="no_way_back", answer="The reply topic cannot carry this message.", **counts)
            targets = [item for item in reachable if (item.text_id is None and route is None) or item.text_id in message.text_ids]
            if route is not None and route not in targets:
                targets.insert(0, route)
            skipped = [SkippedTopic(**item.ref.model_dump(), reason="The channel cannot carry this message.") for item in targets if not carries(item.channel.capabilities.outgoing, manifest)]
            targets = [item for item in targets if carries(item.channel.capabilities.outgoing, manifest)]
            receipt = SendReceipt(message_id=message.id, status="accepted" if targets else "nobody", topics=[item.ref for item in targets], skipped=skipped, **counts)
            if not targets and skipped:
                return receipt
            at = self.clock()
            if targets:
                self.files.publish(pack.folder, pack.id)
                db.execute("INSERT INTO outgoing_packs VALUES (?, ?)", [pack.id, pack.digest])
                for item in targets:
                    queue_message(db, item, pack, reader, repository, at, manifest=manifest, way_back=item == route, message_id=message.id)
            db.execute(
                """INSERT INTO sends VALUES (?, ?, ?, ?, ?) ON CONFLICT(guardian, message_id)
                   DO UPDATE SET fingerprint = excluded.fingerprint, receipt = excluded.receipt, saved_at = excluded.saved_at""",
                [reader.guardian, message.id, digest, receipt.model_dump_json(), at],
            )
        for channel in {item.channel.id for item in targets}:
            self.catalog.signal(channel)
        return receipt

    @staticmethod
    def repeat(db: sqlite3.Connection, reader: Reader, message_id: str, digest: str, cutoff: float) -> SendReceipt | None:
        row = db.execute(
            "SELECT fingerprint, receipt FROM sends WHERE guardian = ? AND message_id = ? AND saved_at > ?",
            [reader.guardian, message_id, cutoff],
        ).fetchone()
        if row is None:
            return None
        if row["fingerprint"] != digest:
            raise PostError("This message ID already names a different message", code="conflict")
        return SendReceipt.model_validate_json(row["receipt"])

    def way_back(self, db: sqlite3.Connection, reader: Reader, reply_to: str, addresses: Addresses) -> SavedTopic | None:
        original = held_letter(db, reader, reply_to)
        if original["source_channel"] is None:
            return None
        item = self.catalog.topic(db, original["source_channel"], original["source_topic"])
        if item is not None and item.topic.purpose == "talk" and item.epoch == original["source_epoch"] and reader.guardian in (item.topic.guardians or ()) and self.catalog.usable(item, addresses):
            return item
        return None
