import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, envelope, insert_letter
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._outgoing import Outgoing, carries
from legion.services.post._pack_files import PackFiles
from legion.services.post._program_keys import ProgramGrant, ProgramKeys
from legion.services.post._staged_pack import PackManifest, StagedPack, stage_pack
from legion.services.post._submission import Submission
from legion.services.post._topic_catalog import Addresses, TopicCatalog
from legion.services.post._topic_data import Channel, OutsideMessage, OutsideReceipt
from legion.services.post._upload import Upload

type LetterNotice = Callable[[Mailbox, str, str | None], object]


PROGRAM_MESSAGES_PER_MINUTE = 60
PROGRAM_WAITING_MESSAGES = 1000


_CHANGED = OutsideReceipt(status="changed", answer="This topic changed. Please send it again.")
_UNREAD = OutsideReceipt(status="unread", answer="Nobody reads this topic.")


class ChannelMailbox:
    def __init__(self, index: MailIndex, files: PackFiles, catalog: TopicCatalog, clock: Callable[[], float], outgoing: Outgoing, notice: LetterNotice) -> None:
        self.index = index
        self.files = files
        self.catalog = catalog
        self.clock = clock
        self.outgoing = outgoing
        self.notice = notice

    @contextmanager
    def bring(self, channel: str, message: OutsideMessage, manifest: Manifest, *, grant: ProgramGrant | None = None) -> Iterator[Submission[OutsideReceipt]]:
        with self.index.connection() as db:
            if grant is not None:
                ProgramKeys.check(db, grant)
            config = self.catalog.channel(db, channel)
            if config is None:
                raise PostError("Channel not found", code="missing")
            if grant is not None and not db.execute("SELECT 1 FROM outside_receipts WHERE channel = ? AND message_id = ?", [channel, message.id]).fetchone():
                at = self.clock()
                self.check_program(db, config, message, manifest, at)
                self.limit_program(db, channel, at)
            if config.writer != message.writer or config.place != message.place:
                db.execute("UPDATE channels SET dropped = dropped + 1 WHERE id = ? AND removed = 0", [channel])
                config = None
        prepared = PackManifest.prepare(manifest)
        if config is None:
            yield Submission(Upload(None, prepared.manifest), receipt=OutsideReceipt(status="dropped"))
            return
        with stage_pack(self.files, prepared) as pack:
            submission = Submission[OutsideReceipt](pack.upload)
            yield submission
            pack.upload.complete()
            submission.receipt = self.accept(channel, message, manifest, pack, grant=grant)

    def accept(self, channel: str, message: OutsideMessage, manifest: Manifest, pack: StagedPack, *, grant: ProgramGrant | None = None) -> OutsideReceipt:
        addresses = self.catalog.addresses(channel)
        with self.index.transaction() as db:
            if grant is not None:
                ProgramKeys.check(db, grant)
            config = self.catalog.channel(db, channel)
            if config is None:
                raise PostError("Channel not found", code="missing")
            if config.writer != message.writer or config.place != message.place:
                db.execute("UPDATE channels SET dropped = dropped + 1 WHERE id = ?", [channel])
                return OutsideReceipt(status="dropped")
            at = self.clock()
            digest = sha256((message.model_dump_json() + pack.digest).encode()).hexdigest()
            prior = db.execute(
                "SELECT fingerprint, receipt FROM outside_receipts WHERE channel = ? AND message_id = ?",
                [channel, message.id],
            ).fetchone()
            if prior is not None:
                if digest != prior["fingerprint"]:
                    raise PostError("This message ID already names a different message", code="conflict")
                return OutsideReceipt.model_validate_json(prior["receipt"])
            if grant is not None:
                self.check_program(db, config, message, manifest, at)
                self.limit_program(db, channel, at)
            else:
                if (config.own_program and message.written_at > at + 60) or (config.mode == "simple" and message.topic is not None):
                    raise PostError("The message time or topic is invalid")
                if not carries(config.capabilities.incoming, manifest):
                    raise PostError("The channel cannot bring this message")
            self.catalog.refresh(db, addresses, channel=channel)
            receipt = self.deliver(db, channel, message, manifest, pack, at, addresses)
            db.execute("INSERT INTO outside_receipts VALUES (?, ?, ?, ?, ?)", [channel, message.id, digest, receipt.model_dump_json(), at])
        if receipt.letter_id is not None:
            row = self.index.lookup(receipt.letter_id)
            if row is not None:
                letter = envelope(row)
                try:
                    self.notice(letter.destination, letter.source_session, letter.reply_session)
                except Exception:
                    logging.getLogger("legion.post").warning("Letter saved; wake failed.")
        return receipt

    def check_program(self, db: sqlite3.Connection, config: Channel, message: OutsideMessage, manifest: Manifest, at: float) -> None:
        if message.written_at > at + 60:
            raise PostError("Set the message time to when it was written")
        if (
            config.mode not in config.capabilities.modes
            or not config.capabilities.incoming
            or not carries(config.capabilities.incoming, manifest)
            or (message.topic is not None and (config.mode != "topics" or self.catalog.topic(db, config.id, message.topic) is None))
        ):
            raise PostError("Choose a topic and message format allowed for this channel", code="forbidden")

    @staticmethod
    def limit_program(db: sqlite3.Connection, channel: str, at: float) -> None:
        recent = db.execute("SELECT count(*) FROM outside_receipts WHERE channel = ? AND saved_at > ?", [channel, at - 60]).fetchone()[0]
        waiting = db.execute("SELECT count(*) FROM letters WHERE source_channel = ? AND state IN ('new', 'taken')", [channel]).fetchone()[0]
        if recent >= PROGRAM_MESSAGES_PER_MINUTE:
            raise PostError("Wait before sending more messages", code="rate")
        if waiting >= PROGRAM_WAITING_MESSAGES:
            raise PostError("Wait for existing messages to be handled", code="rate")

    def deliver(self, db: sqlite3.Connection, channel: str, message: OutsideMessage, manifest: Manifest, pack: StagedPack, at: float, addresses: Addresses) -> OutsideReceipt:
        item = self.catalog.topic(db, channel, message.topic)
        if item is None:
            return _UNREAD
        answer = None
        if message.answers is not None:
            answer = db.execute(
                """SELECT entries.* FROM message_ids JOIN entries ON entries.id = message_ids.entry
                   WHERE message_ids.channel = ? AND message_ids.topic = ? AND message_ids.id = ?""",
                [channel, message.topic or "", message.answers],
            ).fetchone()
            if answer is not None and answer["epoch"] != item.epoch:
                return _CHANGED
        written = message.written_at
        if written > at:
            written = at - 60 if item.channel.own_program else at
        if answer is None and written < item.changed_at:
            return _CHANGED
        if not self.catalog.active(item) or not self.catalog.usable(item, addresses) or item.topic.purpose == "follow":
            return _UNREAD
        repository = next(iter(item.topic.repositories or ()), None)
        if repository is None and answer is not None and answer["repository"] is not None:
            repository = Path(answer["repository"])
        talk = item.topic.purpose == "talk"
        guardian = next(iter(item.topic.guardians or ()), None) if talk else None
        destination = Mailbox(guardian=guardian, repository=repository)
        self.files.publish(pack.folder, pack.id)
        insert_letter(
            db,
            letter_id=pack.id,
            source=f"channel:{channel}",
            source_session="",
            destination=destination,
            message_id=message.id,
            first_line=manifest.first_line,
            digest=pack.digest,
            size=manifest.size,
            at=at,
            reply_to=answer["message_id"] if answer is not None else None,
            reply_session=(answer["session"] if answer is not None else item.last_session) if talk else None,
            source_name=" ".join((message.sender or item.channel.name).split()),
            source_topic=item,
            owner_word=talk and not message.forwarded and (bool(manifest.text.strip()) or any(part.voice for part in manifest.parts)),
            answer_missing=message.answers is not None and answer is None,
        )
        return OutsideReceipt(status="accepted", letter_id=pack.id)

    def dropped(self, channel: str) -> int:
        with self.index.connection() as db:
            row = db.execute("SELECT dropped FROM channels WHERE id = ? AND removed = 0", [channel]).fetchone()
            if row is None:
                raise PostError("Channel not found", code="missing")
            return row["dropped"]
