import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

from legion.core._home import resolve_directory
from legion.services.post._entries import Entries, NewEntry
from legion.services.post._error import PostError
from legion.services.post._history import History, ReceiptCounts
from legion.services.post._mail_index import MailIndex, answerable_letter
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._queue import carries
from legion.services.post._reader import Reader
from legion.services.post._receipts import RECEIPT_SECONDS, fingerprint
from legion.services.post._saved_topic import Addresses, SavedTopic
from legion.services.post._staged_pack import PackManifest, StagedPack, stage_pack
from legion.services.post._submission import Submission
from legion.services.post._topic_data import (
    FailedMessage,
    Filters,
    FilterText,
    Message,
    SendReceipt,
    SkippedTopic,
)
from legion.services.post._topics import Topics


class TopicPost:
    def __init__(self, index: MailIndex, files: PackFiles, topics: Topics, clock: Callable[[], float], history: History, entries: Entries) -> None:
        self.index = index
        self.files = files
        self.topics = topics
        self.clock = clock
        self.history = history
        self.entries = entries

    # Only reads, so a session's context never holds up a writer.
    def preview(self, reader: Reader, place: Path | None, wait: float) -> Filters:
        repository = self.topics.repository(place)
        with self.index.connection(wait=wait) as db:
            topics = self.topics.saved(db)
            counts, recent = self.history.counts(db, reader.guardian), self.history.recent(db, reader.guardian)
        return self.current(reader, repository, counts, self.reachable(topics, self.topics.addresses_of(topics), reader, repository), failures=self.history.failures(recent))

    def filters(self, reader: Reader, place: Path | None) -> Filters:
        repository = self.topics.repository(place)
        addresses = self.topics.addresses()
        with self.index.transaction() as db:
            topics = self.topics.refresh(db, addresses)
            counts, recent = self.history.counts(db, reader.guardian), self.history.recent(db, reader.guardian)
        return self.current(reader, repository, counts, self.reachable(topics, addresses, reader, repository), failures=self.history.failures(recent))

    def reachable(self, topics: list[SavedTopic], addresses: Addresses, reader: Reader, repository: Path | None) -> list[SavedTopic]:
        return [
            item
            for item in topics
            if item.topic.purpose in {"talk", "follow"} and item.topic.allows(reader.guardian, repository) and item.active and item.usable(addresses, reader.guardian, repository)
        ]

    def current(self, reader: Reader, repository: Path | None, counts: ReceiptCounts, topics: list[SavedTopic], *, failures: list[FailedMessage] | None = None) -> Filters:
        return Filters(
            version=fingerprint(reader.guardian, os.path.normcase(str(repository)) if repository is not None else None, *(item.revision for item in topics)),
            texts=[
                FilterText(id=item.text_id, text=item.topic.what_to_send, channel_kind=item.channel.binding.kind if item.channel.binding else None)
                for item in topics
                if item.text_id is not None and item.topic.what_to_send is not None
            ],
            failures=failures,
            **counts,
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
        cutoff = self.clock() - RECEIPT_SECONDS
        with self.index.connection() as db:
            if prior := self.repeat(db, reader, message.id, digest, cutoff):
                return prior
        repository = self.topics.repository(message.repository)
        addresses = self.topics.addresses()
        needs_text, needs_files = bool(manifest.text), bool(manifest.parts)
        with self.index.transaction() as db:
            if prior := self.repeat(db, reader, message.id, digest, cutoff):
                return prior
            topics = self.topics.refresh(db, addresses)
            counts = self.history.counts(db, reader.guardian)
            route = None
            original = None
            resting = []
            if message.reply_to is None:
                reachable = self.reachable(topics, addresses, reader, repository)
                current = self.current(reader, repository, counts, reachable)
                if message.version != current.version or not message.text_ids.issubset({text.id for text in current.texts}):
                    answer = "Nothing sent. Judge again by this list and send with its version, or stop if your reason to send is gone."
                    return SendReceipt(message_id=message.id, status="current", current=current, answer=answer, **counts)
                targets = [item for item in reachable if item.text_id is None or item.text_id in message.text_ids]
                resting = [
                    SkippedTopic(**item.ref.model_dump(), reason="This topic rests in simple mode.")
                    for item in topics
                    if item.resting
                    and item.topic.purpose in {"talk", "follow"}
                    and (item.text_id is None or item.text_id in message.text_ids)
                    and item.topic.allows(reader.guardian, repository)
                    and item.usable(addresses, reader.guardian, repository)
                ]
            else:
                original = answerable_letter(db, reader, message.reply_to, self.index.finished_cutoff())
                route = self.topics.way_back(db, original, reader.guardian, addresses)
                if route is None:
                    return SendReceipt(message_id=message.id, status="no_way_back", answer="This letter has no way back through a topic.", **counts)
                if not carries(route.channel.capabilities.outgoing, needs_text=needs_text, needs_files=needs_files):
                    return SendReceipt(message_id=message.id, status="no_way_back", answer="The reply topic cannot carry this message.", **counts)
                targets = [route]
            skipped = [
                SkippedTopic(**item.ref.model_dump(), reason="The channel cannot carry this message.")
                for item in targets
                if not carries(item.channel.capabilities.outgoing, needs_text=needs_text, needs_files=needs_files)
            ]
            targets = [item for item in targets if carries(item.channel.capabilities.outgoing, needs_text=needs_text, needs_files=needs_files)]
            receipt = SendReceipt(message_id=message.id, status="accepted" if targets else "nobody", topics=[item.ref for item in targets], skipped=[*skipped, *resting], **counts)
            if not targets and skipped:
                return receipt
            at = self.clock()
            if targets:
                self.files.publish(pack.folder, pack.id)
                db.execute("INSERT INTO outgoing_packs VALUES (?, ?)", [pack.id, pack.digest])
                for item in targets:
                    topic = item.topic.id or ""
                    is_reply = item == route
                    self.entries.insert(
                        db,
                        NewEntry(
                            kind="reply" if is_reply else "message",
                            channel=item.channel.id,
                            topic=topic,
                            pack=pack.id,
                            guardian=reader.guardian,
                            session=reader.session,
                            repository=str(repository) if repository is not None else None,
                            purpose=None if is_reply else item.topic.purpose,
                            text_id=None if is_reply else item.text_id,
                            message_id=message.id,
                            provider_id=(original["reply_to"] or original["message_id"]) if original is not None else None,
                            epoch=item.epoch,
                            needs_text=needs_text,
                            needs_files=needs_files,
                            at=at,
                        ),
                    )
                    db.execute("UPDATE topics SET last_session = ? WHERE channel = ? AND id = ?", [reader.session, item.channel.id, topic])
            self.index.receipts.save(db, "topic", reader.guardian, message.id, digest, receipt.model_dump_json(), at=at)
        for channel in {item.channel.id for item in targets}:
            self.entries.signal(channel)
        return receipt

    def repeat(self, db: sqlite3.Connection, reader: Reader, message_id: str, digest: str, cutoff: float) -> SendReceipt | None:
        row = self.index.receipts.find(db, "topic", reader.guardian, message_id, cutoff=cutoff)
        if row is None:
            return None
        return SendReceipt.model_validate_json(self.index.receipts.check("topic", row, digest))
