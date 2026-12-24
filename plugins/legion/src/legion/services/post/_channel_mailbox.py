import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._outgoing import Outgoing, carries
from legion.services.post._pack_files import PackFiles
from legion.services.post._staged_pack import PackManifest, StagedPack, stage_pack
from legion.services.post._submission import Submission
from legion.services.post._topic_catalog import TopicCatalog
from legion.services.post._topic_data import OutsideMessage, OutsideReceipt


_CHANGED = OutsideReceipt(status="changed", answer="This topic changed. Please send it again.")
_UNREAD = OutsideReceipt(status="unread", answer="Nobody reads this topic.")


class ChannelMailbox:
    def __init__(self, index: MailIndex, files: PackFiles, catalog: TopicCatalog, clock: Callable[[], float], outgoing: Outgoing, session_exists: Callable[[str], bool]) -> None:
        self.index = index
        self.files = files
        self.catalog = catalog
        self.clock = clock
        self.outgoing = outgoing
        self.session_exists = session_exists

    @contextmanager
    def bring(self, channel: str, message: OutsideMessage, manifest: Manifest) -> Iterator[Submission[OutsideReceipt]]:
        with stage_pack(self.files, PackManifest.prepare(manifest)) as pack:
            submission = Submission[OutsideReceipt](pack.upload)
            yield submission
            pack.upload.complete()
            submission.receipt = self.accept(channel, message, manifest, pack)

    def accept(self, channel: str, message: OutsideMessage, manifest: Manifest, pack: StagedPack) -> OutsideReceipt:
        with self.index.transaction() as db:
            config = self.catalog.channel(db, channel)
            if config is None:
                raise PostError("Channel not found", code="missing")
            if config.writer != message.writer or config.place != message.place:
                db.execute("UPDATE channels SET dropped = dropped + 1 WHERE id = ?", [channel])
                return OutsideReceipt(status="dropped")
            at = self.clock()
            if message.written_at > at + 60 or (config.mode == "simple" and message.topic is not None):
                raise PostError("The message time or topic is invalid")
            if not carries(config.capabilities.incoming, manifest):
                raise PostError("The channel cannot bring this message")
            digest = sha256((message.model_dump_json() + pack.digest).encode()).hexdigest()
            prior = db.execute(
                "SELECT fingerprint, receipt FROM outside_receipts WHERE channel = ? AND message_id = ?",
                [channel, message.id],
            ).fetchone()
            if prior is not None:
                if digest != prior["fingerprint"]:
                    raise PostError("This message ID already names a different message", code="conflict")
                return OutsideReceipt.model_validate_json(prior["receipt"])
            receipt = self.deliver(db, channel, message, manifest, pack, at)
            db.execute("INSERT INTO outside_receipts VALUES (?, ?, ?, ?, ?)", [channel, message.id, digest, receipt.model_dump_json(), at])
            return receipt

    def deliver(self, db: sqlite3.Connection, channel: str, message: OutsideMessage, manifest: Manifest, pack: StagedPack, at: float) -> OutsideReceipt:
        self.catalog.refresh(db)
        item = self.catalog.topic(db, channel, message.topic)
        if item is None:
            return _UNREAD
        written = message.written_at if message.written_at <= at else at - 60
        if written < item.changed_at:
            return _CHANGED
        if not self.catalog.active(item) or item.topic.purpose == "follow":
            return _UNREAD
        answer = None
        missing_answer = False
        if message.answers is not None:
            known = db.execute(
                "SELECT entry, epoch FROM message_ids WHERE channel = ? AND topic = ? AND id = ?",
                [channel, message.topic or "", message.answers],
            ).fetchone()
            if known is None or known["epoch"] != item.epoch:
                return _CHANGED
            answer = db.execute("SELECT * FROM entries WHERE id = ?", [known["entry"]]).fetchone()
            missing_answer = answer is None
        repository = next(iter(item.topic.repositories or ()), None)
        if repository is None and answer is not None and answer["repository"] is not None:
            repository = Path(answer["repository"])
        talk = item.topic.purpose == "talk"
        guardian = next(iter(item.topic.guardians or ()), None) if talk else None
        destination = Mailbox(guardian=guardian, repository=repository)
        notice = None
        if talk:
            notice = answer["session"] if answer is not None else item.last_session
            if notice is not None and not self.session_exists(notice):
                notice = None
        self.files.publish(pack.folder, pack.id)
        db.execute(
            """INSERT INTO letters(letter_id, source, source_session, destination, destination_key, message_id,
                   reply_to, state, saved_at, manifest_digest, authority, source_channel, source_topic, source_epoch,
                   what_comes_in, reply_session, first_line, answer_missing)
               VALUES (?, ?, '', ?, ?, ?, ?, 'new', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            [
                pack.id,
                f"channel:{channel}",
                destination.model_dump_json(),
                destination.key,
                message.id,
                answer["pack"] if answer is not None else None,
                at,
                pack.digest,
                "owner_word" if talk else "information",
                channel,
                message.topic,
                item.epoch,
                item.topic.what_comes_in,
                notice,
                manifest.first_line,
                missing_answer,
            ],
        )
        return OutsideReceipt(status="accepted", letter_id=pack.id)

    def dropped(self, channel: str) -> int:
        with self.index.connection() as db:
            row = db.execute("SELECT dropped FROM channels WHERE id = ?", [channel]).fetchone()
            if row is None:
                raise PostError("Channel not found", code="missing")
            return row["dropped"]
