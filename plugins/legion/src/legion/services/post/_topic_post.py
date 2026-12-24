import json
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from legion.core._home import resolve_directory
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, expire_repeat
from legion.services.post._mailbox import Mailbox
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
from legion.services.post._topic_catalog import TopicCatalog
from legion.services.post._topic_data import (
    Filters,
    FilterText,
    Message,
    SavedTopic,
    SendReceipt,
)


def fingerprint(*values: str | None) -> str:
    return sha256(json.dumps(values, ensure_ascii=True).encode()).hexdigest()


@dataclass(frozen=True)
class Route:
    topic: SavedTopic | None = None
    guardian: str | None = None
    has_return: bool = True


class TopicPost:
    def __init__(self, index: MailIndex, files: PackFiles, catalog: TopicCatalog, clock: Callable[[], float], outgoing: Outgoing) -> None:
        self.index = index
        self.files = files
        self.catalog = catalog
        self.clock = clock
        self.outgoing = outgoing

    def reachable(self, db: sqlite3.Connection, reader: Reader, repository: Path | None) -> list[SavedTopic]:
        self.catalog.refresh(db)
        return [item for item in self.catalog.topics(db) if item.topic.purpose in {"talk", "follow"} and item.allows(reader.guardian, repository) and self.catalog.active(item)]

    def filters(self, reader: Reader, place: Path | None) -> Filters:
        repository = self.catalog.repository(place)
        with self.index.transaction() as db:
            return self.current(db, reader, repository, self.reachable(db, reader, repository))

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
        missing_repository = False
        try:
            repository = self.catalog.repository(message.repository)
        except PostError:
            missing_repository = True
            repository = None
            if message.repository is not None and message.repository.is_absolute():
                with suppress(OSError, RuntimeError, ValueError):
                    repository = resolve_directory(message.repository)
        with self.index.transaction() as db:
            first = db.execute(
                "SELECT fingerprint, receipt FROM sends WHERE guardian = ? AND message_id = ?",
                [reader.guardian, message.id],
            ).fetchone()
            digest = fingerprint(os.path.normcase(str(repository)) if repository is not None else None, message.reply_to, pack.digest)
            if first is not None:
                if (missing_repository and repository is None) or digest != first["fingerprint"]:
                    raise PostError("This message ID already names a different message", code="conflict")
                return SendReceipt.model_validate_json(first["receipt"])
            if missing_repository:
                raise PostError("Post needs a known repository")
            cutoff = self.clock() - KEEP_SECONDS
            self.index.reject_letter_repeat(db, reader.guardian, message.id, cutoff)
            reachable = self.reachable(db, reader, repository)
            current = self.current(db, reader, repository, reachable)
            if message.version != current.version or not message.text_ids.issubset({text.id for text in current.texts}):
                return SendReceipt(status="current", current=current, failed=current.failed, unconfirmed=current.unconfirmed)
            route = self.way_back(db, reader, message.reply_to)
            if not route.has_return:
                return SendReceipt(status="no_way_back", failed=current.failed, unconfirmed=current.unconfirmed)
            targets = [item for item in reachable if (item.text_id is None and message.reply_to is None) or (item.text_id is not None and item.text_id in message.text_ids)]
            if route.topic is not None and route.topic not in targets:
                targets.insert(0, route.topic)
            if any(not carries(item.channel.capabilities.outgoing, manifest) for item in targets):
                raise PostError("A matching channel cannot carry this message")
            at = self.clock()
            if targets or route.guardian is not None:
                self.files.publish(pack.folder, pack.id)
            if targets:
                db.execute("INSERT INTO outgoing_packs VALUES (?, ?)", [pack.id, pack.digest])
                for item in targets:
                    queue_message(db, item, pack, reader, repository, at, manifest=manifest, way_back=item == route.topic)
            if route.guardian is not None:
                expire_repeat(db, reader.guardian, message.id, cutoff)
                self.reply_letter(db, reader, message, pack, repository, route.guardian, manifest.first_line, at)
            receipt = SendReceipt(
                status="accepted" if targets or route.guardian is not None else "nobody",
                topics=[item.ref for item in targets],
                letter_id=pack.id if route.guardian is not None else None,
                failed=current.failed,
                unconfirmed=current.unconfirmed,
            )
            db.execute("INSERT INTO sends VALUES (?, ?, ?, ?)", [reader.guardian, message.id, digest, receipt.model_dump_json()])
            return receipt

    def way_back(self, db: sqlite3.Connection, reader: Reader, reply_to: str | None) -> Route:
        if reply_to is None:
            return Route()
        original = db.execute(
            "SELECT * FROM letters WHERE letter_id = ? AND state = 'taken' AND taken_guardian = ? AND taken_session = ?",
            [reply_to, reader.guardian, reader.session],
        ).fetchone()
        if original is None:
            raise PostError("The session no longer holds the letter it is answering", code="conflict")
        if original["source_channel"] is None:
            guardian = original["source"]
            return Route(guardian=guardian, has_return=self.catalog.guardian_exists(guardian))
        item = self.catalog.topic(db, original["source_channel"], original["source_topic"])
        if item is None or item.topic.purpose != "talk" or not self.catalog.active(item) or item.epoch != original["source_epoch"] or reader.guardian not in (item.topic.guardians or ()):
            return Route(has_return=False)
        return Route(topic=item)

    @staticmethod
    def reply_letter(db: sqlite3.Connection, reader: Reader, message: Message, pack: StagedPack, repository: Path | None, guardian: str, first_line: str, at: float) -> None:
        destination = Mailbox(guardian=guardian, repository=repository)
        original = db.execute("SELECT source_session FROM letters WHERE letter_id = ?", [message.reply_to]).fetchone()
        db.execute(
            """INSERT INTO letters(letter_id, source, source_session, destination, destination_key, message_id,
                   reply_to, state, saved_at, manifest_digest, reply_session, first_line)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'new', ?, ?, ?, ?)""",
            [pack.id, reader.guardian, reader.session, destination.model_dump_json(), destination.key, message.id, message.reply_to, at, pack.digest, original["source_session"], first_line],
        )
