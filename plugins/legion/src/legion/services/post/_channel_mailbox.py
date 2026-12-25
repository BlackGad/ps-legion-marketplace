import logging
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, envelope, insert_letter
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest, first_line_preview
from legion.services.post._menu_choice import MenuChoice
from legion.services.post._outgoing import Outgoing, carries
from legion.services.post._pack_files import PackFiles
from legion.services.post._program_keys import ProgramGrant, ProgramKeys
from legion.services.post._receipts import fingerprint
from legion.services.post._staged_pack import PackManifest, StagedPack, stage_pack
from legion.services.post._submission import Submission
from legion.services.post._topic_catalog import Addresses, TopicCatalog
from legion.services.post._topic_data import (
    CLOCK_SECONDS,
    Channel,
    OutsideMessage,
    OutsideReceipt,
    SavedTopic,
)
from legion.services.post._upload import Upload
from legion.services.post.skill import Refusal

type LetterNotice = Callable[[Mailbox, str, str | None], object]


_CHANGED = OutsideReceipt(status="changed", answer="This topic changed. Please send it again.")
_UNREAD = OutsideReceipt(status="unread", answer="Nobody reads this topic.")


def source(channel: str) -> str:
    return f"channel:{channel}"


@dataclass(frozen=True)
class Intake:
    prepared: PackManifest
    content: str
    topic: SavedTopic | None
    choice: MenuChoice


class ChannelMailbox:
    def __init__(
        self,
        index: MailIndex,
        files: PackFiles,
        catalog: TopicCatalog,
        clock: Callable[[], float],
        outgoing: Outgoing,
        notice: LetterNotice,
        *,
        messages_per_minute: int,
        waiting_per_topic: int,
    ) -> None:
        self.index = index
        self.files = files
        self.catalog = catalog
        self.clock = clock
        self.outgoing = outgoing
        self.notice = notice
        self.messages_per_minute = messages_per_minute
        self.waiting_per_topic = waiting_per_topic

    @contextmanager
    def bring(
        self, channel: str, message: OutsideMessage, manifest: Manifest, *, file_ids: list[str] | None = None, revision: str | None = None, grant: ProgramGrant | None = None
    ) -> Iterator[Submission[OutsideReceipt]]:
        intake = self.inspect(channel, message, manifest, file_ids, revision, grant)
        if isinstance(intake, OutsideReceipt):
            yield Submission(Upload(None, manifest), receipt=intake)
            return
        choice = intake.choice
        prepared = intake.prepared if choice.manifest is manifest else PackManifest.prepare(choice.manifest)
        with stage_pack(self.files, prepared, downloading=bool(file_ids)) as stage:
            submission = Submission[OutsideReceipt](stage.upload)
            yield submission
            stage.upload.complete()
            pack = stage
            if file_ids:
                manifest = Manifest(text=manifest.text, parts=stage.upload.downloaded)
                choice = MenuChoice(manifest)
                measured = PackManifest.prepare(manifest)
                self.files.write_manifest(stage.folder, measured.data)
                pack = replace(stage, digest=measured.digest)
            submission.receipt = self.accept(channel, message, manifest, pack, choice, intake.content, starting=intake.topic, revision=revision, grant=grant)

    def checked(self, db: sqlite3.Connection, channel: str, message: OutsideMessage | Refusal, revision: str | None, grant: ProgramGrant | None) -> Channel | None:
        if grant is not None:
            ProgramKeys.check(db, grant)
        config = self.catalog.channel(db, channel)
        if config is None or (revision is not None and (config.binding is None or revision != config.binding.revision)):
            raise PostError("Channel not found", code="missing")
        if config.writer != message.writer or config.place != message.place:
            db.execute("UPDATE channels SET dropped = dropped + 1 WHERE id = ? AND removed = 0", [channel])
            return None
        return config

    def refuse(self, channel: str, message: OutsideMessage | Refusal, revision: str, reason: str | None) -> OutsideReceipt:
        with self.index.connection() as db:
            paired = self.checked(db, channel, message, revision, None)
            return OutsideReceipt(status="dropped", answer=reason if paired else None)

    def inspect(self, channel: str, message: OutsideMessage, manifest: Manifest, file_ids: list[str] | None, revision: str | None, grant: ProgramGrant | None) -> Intake | OutsideReceipt:
        with self.index.connection() as db:
            config = self.checked(db, channel, message, revision, grant)
            if config is None:
                return OutsideReceipt(status="dropped")
            prepared = PackManifest.prepare(manifest)
            content = fingerprint(message.model_dump_json(), prepared.digest, *(file_ids or []))
            item = self.catalog.topic(db, channel, message.topic)
            choice = MenuChoice(manifest) if file_ids else MenuChoice.read(config, message, manifest)
            if prior := self.index.receipts.find(db, "channel", channel, message.id):
                # A program still sends the whole multipart body.
                if revision is not None:
                    return self.repeat(prior, content)
            else:
                if file_ids and "files" not in config.capabilities.incoming:
                    raise PostError("This channel cannot receive files", code="forbidden")
                self.check_message(db, config, message, manifest, self.clock(), item, choice)
            return Intake(prepared, content, item, choice)

    def repeat(self, prior: sqlite3.Row, content: str) -> OutsideReceipt:
        return OutsideReceipt.model_validate_json(self.index.receipts.check("channel", prior, content))

    def accept(
        self,
        channel: str,
        message: OutsideMessage,
        manifest: Manifest,
        pack: StagedPack,
        choice: MenuChoice,
        content: str,
        *,
        starting: SavedTopic | None,  # The topic when the message began to arrive.
        revision: str | None = None,
        grant: ProgramGrant | None = None,
    ) -> OutsideReceipt:
        addresses = self.catalog.addresses(channel)
        with self.index.transaction() as db:
            config = self.checked(db, channel, message, revision, grant)
            if config is None:
                return OutsideReceipt(status="dropped")
            at = self.clock()
            if prior := self.index.receipts.find(db, "channel", channel, message.id):
                return self.repeat(prior, content)
            self.catalog.refresh(db, addresses, channel=channel)
            item = self.catalog.topic(db, channel, message.topic)
            current = MenuChoice.read(config, message, manifest)
            self.check_message(db, config, message, manifest, at, item, current)
            written = message.written_at
            if written > at:
                written = at - CLOCK_SECONDS if config.own_program else at
            quoted = self.quoted(db, channel, message)
            # A reply to Legion's answer from the menu is an ordinary message.
            answer = quoted if quoted is not None and quoted["purpose"] != "answer" else None
            epoch = item.epoch if item is not None else None
            moved = item is not None and (answer["epoch"] != epoch if answer is not None else written < item.changed_at)
            if current != choice or current.gone or written < current.changed_at:
                receipt = _CHANGED
            elif item is None and message.topic is not None:
                receipt = _UNREAD
            elif (starting.epoch if starting is not None else None) != epoch or moved:
                receipt = _CHANGED
            elif current.report is not None:
                receipt = OutsideReceipt(status="accepted", action=current.report, epoch=epoch)
            elif item is None:
                receipt = _UNREAD
            else:
                missing = message.answers is not None and quoted is None
                seen_right = starting.orders_id if starting is not None else None
                receipt = self.deliver(db, channel, message, current, pack, at, addresses, item, seen_right=seen_right, answer=answer, answer_missing=missing)
            # A repeated menu choice returns its receipt without starting another answer.
            saved = receipt.model_dump_json(exclude={"action", "epoch"})
            self.index.receipts.save(db, "channel", channel, message.id, content, saved)
        if receipt.letter_id is not None:
            row = self.index.lookup(receipt.letter_id)
            if row is not None:
                letter = envelope(row)
                try:
                    self.notice(letter.destination, letter.source_session, letter.reply_session)
                except Exception:
                    logging.getLogger("legion.post").warning("Letter saved; wake failed.")
        return receipt

    def check_message(self, db: sqlite3.Connection, config: Channel, message: OutsideMessage, manifest: Manifest, at: float, item: SavedTopic | None, choice: MenuChoice) -> None:
        if config.own_program and message.written_at > at + CLOCK_SECONDS:
            raise PostError("The message time or topic is invalid")
        if (
            not config.capabilities.incoming
            or not carries(config.capabilities.incoming, manifest)
            # What goes on as a letter is checked like typed text.
            or (choice.report is None and not choice.gone and not carries(config.capabilities.incoming, choice.manifest))
            or (config.mode == "simple" and message.topic is not None)
            or (message.menu is not None and not config.has_menu)
        ):
            raise PostError("Choose a topic and message format allowed for this channel", code="forbidden")
        recent = self.index.receipts.count_since(db, "channel", config.id, at - 60)
        if recent >= self.messages_per_minute:
            raise PostError("Wait before sending more messages", code="rate")
        if item is not None and choice.report is None and self.catalog.active(item) and (item.topic.purpose != "follow" or choice.item_message):
            waiting = db.execute(
                "SELECT count(*) FROM letters WHERE source_channel = ? AND source_topic IS ? AND state IN ('new', 'taken')",
                [config.id, item.topic.id],
            ).fetchone()[0]
            if waiting >= self.waiting_per_topic:
                raise PostError("Wait for existing messages to be handled", code="backlog")

    @staticmethod
    def quoted(db: sqlite3.Connection, channel: str, message: OutsideMessage) -> sqlite3.Row | None:
        # The entry that the message answers, when Legion still knows it.
        if message.answers is None:
            return None
        return db.execute(
            """SELECT entries.* FROM message_ids JOIN entries ON entries.id = message_ids.entry
               WHERE message_ids.channel = ? AND message_ids.topic = ? AND message_ids.id = ?""",
            [channel, message.topic or "", message.answers],
        ).fetchone()

    def deliver(
        self,
        db: sqlite3.Connection,
        channel: str,
        message: OutsideMessage,
        choice: MenuChoice,
        pack: StagedPack,
        at: float,
        addresses: Addresses,
        item: SavedTopic,
        *,
        seen_right: str | None,
        answer: sqlite3.Row | None,
        answer_missing: bool,
    ) -> OutsideReceipt:
        manifest = choice.manifest
        follow = item.topic.purpose == "follow"
        if not self.catalog.active(item) or not self.catalog.usable(item, addresses) or (follow and not choice.item_message):
            return _UNREAD
        repositories = item.topic.repositories or frozenset()
        # With none or several the letter has no address, and the owner gives it to a Guardian.
        repository = next(iter(repositories)) if len(repositories) == 1 else None
        if repository is None and not follow and answer is not None and answer["repository"] is not None:
            repository = Path(answer["repository"])
        talk = item.topic.purpose == "talk"
        guardian = next(iter(item.topic.guardians or ()), None) if talk else None
        destination = Mailbox(guardian=guardian, repository=repository)
        self.files.publish(pack.folder, pack.id)
        owner_word = talk and message.own_word and (bool(manifest.text.strip()) or any(part.voice for part in manifest.parts))
        insert_letter(
            db,
            letter_id=pack.id,
            source=source(channel),
            source_session="",
            destination=destination,
            message_id=message.id,
            first_line=manifest.first_line,
            digest=pack.digest,
            size=manifest.size,
            at=at,
            quoted_message_id=answer["message_id"] if answer is not None else None,
            reply_session=(answer["session"] if answer is not None else item.last_session) if talk else None,
            source_name=first_line_preview(message.sender or "") or first_line_preview(item.channel.name) or channel,
            source_topic=item,
            owner_word=owner_word,
            order_right=item.order_right(seen_right, message.written_at, at, choice.changed_at) if owner_word else None,
            answer_missing=answer_missing,
        )
        return OutsideReceipt(status="accepted", letter_id=pack.id)

    def dropped(self, channel: str) -> int:
        with self.index.connection() as db:
            row = db.execute("SELECT dropped FROM channels WHERE id = ? AND removed = 0", [channel]).fetchone()
            if row is None:
                raise PostError("Channel not found", code="missing")
            return row["dropped"]
