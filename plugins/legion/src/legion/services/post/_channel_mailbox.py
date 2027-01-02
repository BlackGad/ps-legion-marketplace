import logging
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import KW_ONLY, dataclass
from pathlib import Path

from legion.services.post._error import PostError
from legion.services.post._mail_index import (
    MailIndex,
    envelope,
    insert_letter,
    previous_version,
    read_channel,
)
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest, first_line_preview
from legion.services.post._menu_choice import MenuChoice
from legion.services.post._owner_emoji import OwnerEmoji
from legion.services.post._part import flat_name
from legion.services.post._pack_files import PackFiles
from legion.services.post._program_keys import ProgramGrant, ProgramKeys
from legion.services.post._queue import carries
from legion.services.post._receipts import fingerprint
from legion.services.post._saved_topic import Addresses, SavedTopic
from legion.services.post._staged_pack import PackManifest, StagedPack, stage_pack
from legion.services.post._submission import Submission
from legion.services.post._topic_data import (
    CLOCK_SECONDS,
    Channel,
    OutsideMessage,
    OutsideReceipt,
)
from legion.services.post._topics import Topics
from legion.services.post._upload import Upload

type LetterNotice = Callable[[Mailbox, str, str | None], bool]  # Whether a session is open for the letter.


_CHANGED = OutsideReceipt(status="changed", answer="This topic changed. Please send it again.")
_UNREAD = OutsideReceipt(status="unread", answer="Nobody reads this topic.")
_EMOJI = re.compile(r"[0-9#*]\ufe0f?\u20e3|.\ufe0f|ℹ|[①-⒛⓪-⓿❶-➓]")


@dataclass(frozen=True)
class SkillSource:
    channel: str
    revision: str


type ChannelSource = ProgramGrant | SkillSource


@dataclass(frozen=True)
class Intake:
    prepared: PackManifest
    content: str
    topic: SavedTopic | None
    choice: MenuChoice


@dataclass(eq=False)
class ChannelMailbox:
    index: MailIndex
    files: PackFiles
    topics: Topics
    clock: Callable[[], float]
    notice: LetterNotice
    _: KW_ONLY
    messages_per_minute: int
    waiting_per_topic: int

    @contextmanager
    def bring(self, source: ChannelSource, message: OutsideMessage, manifest: Manifest) -> Iterator[Submission[OutsideReceipt]]:
        if any("/" in part.display_name for part in manifest.parts):
            manifest = manifest.model_copy(
                update={
                    "parts": [part.model_copy(update={"display_name": flat_name(part.display_name)}) for part in manifest.parts],
                }
            )
        intake = self._inspect(source, message, manifest)
        if isinstance(intake, OutsideReceipt):
            yield Submission(Upload(None, manifest), receipt=intake)
            return
        choice = intake.choice
        prepared = intake.prepared if choice.manifest is manifest else PackManifest.prepare(choice.manifest)
        with stage_pack(self.files, prepared) as stage:
            submission = Submission[OutsideReceipt](stage.upload)
            yield submission
            stage.upload.complete()
            submission.receipt = self._accept(source, message, manifest, stage, choice, intake.content, starting=intake.topic)

    def owner_emoji(self, source: ChannelSource, reaction: OwnerEmoji) -> None:
        with self.index.transaction() as db:
            config = self._checked(db, source, reaction.writer, reaction.place)
            if config is None or "emojis" not in config.capabilities.incoming:
                return
            # Some channels know the message ID but do not include the topic with a reaction.
            selected = (reaction.topic or "") if "topic" in reaction.model_fields_set else None
            rows = db.execute(
                """SELECT entries.id, entries.topic FROM message_ids JOIN entries ON entries.id = message_ids.entry
                   WHERE message_ids.channel = ? AND message_ids.id = ? AND (? IS NULL OR message_ids.topic = ?)
                     AND entries.kind IN ('message', 'reply') AND entries.guardian IS NOT NULL LIMIT 2""",
                [config.id, reaction.message, selected, selected],
            ).fetchall()
            if len(rows) != 1:
                return
            row = rows[0]
            topic = self.topics.topic(db, config.id, row["topic"] or None)
            if topic is None or topic.resting:
                return
            db.execute("UPDATE entries SET emoji = ? WHERE id = ?", [reaction.emoji, row["id"]])

    def _checked(self, db: sqlite3.Connection, source: ChannelSource, writer: object, place: object) -> Channel | None:
        if isinstance(source, ProgramGrant):
            ProgramKeys.check(db, source)
        config = read_channel(db, source.channel)
        if config is None or (isinstance(source, SkillSource) and (config.binding is None or source.revision != config.binding.revision)):
            raise PostError("Channel not found", code="missing")
        if config.writer != writer or config.place != place:
            db.execute("UPDATE channels SET dropped = dropped + 1 WHERE id = ? AND removed = 0", [source.channel])
            return None
        return config

    def drop_stranger(self, source: SkillSource, writer: object, place: object) -> OutsideReceipt:
        with self.index.connection() as db:
            self._checked(db, source, writer, place)
        return OutsideReceipt(status="dropped")

    def _inspect(self, source: ChannelSource, message: OutsideMessage, manifest: Manifest) -> Intake | OutsideReceipt:
        connect = self.index.connection if message.edits is None else self.index.transaction
        with connect() as db:
            config = self._checked(db, source, message.writer, message.place)
            if config is None:
                return OutsideReceipt(status="dropped")
            prepared = PackManifest.prepare(manifest)
            content = fingerprint(message.model_dump_json(), prepared.digest)
            item = self.topics.topic(db, source.channel, message.topic)
            prior = self.index.receipts.find(db, "channel", source.channel, message.id)
            # An own program still sends the whole multipart body on a repeat.
            if prior is not None and isinstance(source, SkillSource):
                return self._repeat(prior, content)
            choice = MenuChoice.read(config, message, manifest)
            if prior is None and message.edits is not None and item is not None:
                previous = previous_version(db, source.channel, item.topic.id, item.epoch, message.edits, self.index.finished_cutoff()) if not manifest.parts else None
                digest = prepared.digest if choice.manifest is manifest else PackManifest.prepare(choice.manifest).digest
                quoted = self._quoted(db, source.channel, message) if previous is not None else None
                quote_id = quoted["message_id"] if quoted is not None and quoted["kind"] != "answer" else None
                if (
                    previous is not None
                    and previous["authority"] != "edited"
                    and previous["manifest_digest"] == digest
                    and (quote_id is None or previous["quoted_message_id"] in (None, quote_id))
                    and (message.own_word or previous["authority"] not in {"order", "owner_word"})
                ):
                    self._end_earlier_orders(db, item, message.edits, previous["message_id"])
                    receipt = OutsideReceipt(status="dropped")
                    with suppress(PostError):
                        self._check_message(db, config, message, manifest, self.clock(), choice)
                        self.index.receipts.save(db, "channel", source.channel, message.id, content, receipt.model_dump_json())
                    return receipt
                self._end_earlier_orders(db, item, message.edits, message.id)
                # Keep the withdrawal even if Post refuses the edit or its upload fails.
                db.commit()
            if prior is None:
                self._check_message(db, config, message, manifest, self.clock(), choice)
                if message.edits is None:
                    self._check_waiting(db, item, choice)
            return Intake(prepared, content, item, choice)

    def _repeat(self, prior: sqlite3.Row, content: str) -> OutsideReceipt:
        return OutsideReceipt.model_validate_json(self.index.receipts.check("channel", prior, content))

    def _accept(
        self,
        source: ChannelSource,
        message: OutsideMessage,
        manifest: Manifest,
        pack: StagedPack,
        choice: MenuChoice,
        content: str,
        *,
        starting: SavedTopic | None,  # The topic when the message began to arrive.
    ) -> OutsideReceipt:
        channel = source.channel
        addresses = self.topics.addresses(channel)
        with self.index.transaction() as db:
            config = self._checked(db, source, message.writer, message.place)
            if config is None:
                return OutsideReceipt(status="dropped")
            at = self.clock()
            if prior := self.index.receipts.find(db, "channel", channel, message.id):
                return self._repeat(prior, content)
            self.topics.refresh(db, addresses, channel=channel)
            item = self.topics.topic(db, channel, message.topic)
            current = MenuChoice.read(config, message, manifest)
            self._check_message(db, config, message, manifest, at, current)
            written = message.written_at
            if written > at:
                written = at - CLOCK_SECONDS if config.own_program else at
            quoted = self._quoted(db, channel, message)
            # A reply to Legion's answer from the menu is an ordinary message.
            answer = quoted if quoted is not None and quoted["kind"] != "answer" else None
            epoch = item.epoch if item is not None else None
            moved = item is not None and (answer["epoch"] != epoch if answer is not None else written < item.changed_at)
            if current != choice or current.gone or written < current.changed_at:
                receipt = _CHANGED
            elif item is None and message.topic is not None:
                receipt = _UNREAD
            elif (starting.epoch if starting is not None else None) != epoch or moved:
                receipt = _CHANGED
            else:
                if current.report is not None:
                    receipt = OutsideReceipt(status="accepted", action=current.report, epoch=epoch)
                elif item is None:
                    receipt = _UNREAD
                else:
                    self._check_waiting(db, item, current)
                    missing = message.answers is not None and quoted is None
                    seen_right = starting.orders_id if starting is not None else None
                    receipt = self._deliver(db, channel, message, current, pack, at, addresses, item, seen_right=seen_right, answer=answer, answer_missing=missing)
                if message.edits is not None and item is not None and receipt.status == "accepted":
                    self._end_earlier_orders(db, item, message.edits, message.id)
            # A repeated menu choice returns its receipt without starting another answer.
            saved = receipt.model_dump_json(exclude={"action", "epoch"})
            self.index.receipts.save(db, "channel", channel, message.id, content, saved)
        if receipt.letter_id is not None:
            row = self.index.lookup(receipt.letter_id)
            if row is not None:
                letter = envelope(row)
                try:
                    found = self.notice(letter.destination, letter.source_session, letter.reply_session)
                    if letter.destination.guardian is not None and not found:
                        name = letter.destination.guardian.capitalize()
                        receipt = receipt.model_copy(update={"answer": f"{name} is not open. Your message waits."})
                except Exception:
                    logging.getLogger("legion.post").warning("Letter saved; wake failed.")
        return receipt

    @staticmethod
    def _end_earlier_orders(db: sqlite3.Connection, item: SavedTopic, original: str, edit: str) -> None:
        db.execute(
            """UPDATE letters SET authority = 'edited', order_right = NULL
               WHERE source_channel = ? AND source_topic IS ? AND source_epoch = ?
                 AND (message_id = ? OR reply_to = ?) AND state <> 'done' AND message_id <> ?""",
            [item.channel.id, item.topic.id, item.epoch, original, original, edit],
        )

    def _check_message(self, db: sqlite3.Connection, config: Channel, message: OutsideMessage, manifest: Manifest, at: float, choice: MenuChoice) -> None:
        if config.own_program and message.written_at > at + CLOCK_SECONDS:
            raise PostError("The message time or topic is invalid")
        if (
            not config.capabilities.incoming
            or not carries(config.capabilities.incoming, needs_text=bool(manifest.text), needs_files=bool(manifest.parts))
            # What goes on as a letter is checked like typed text.
            or (choice.report is None and not choice.gone and not carries(config.capabilities.incoming, needs_text=bool(choice.manifest.text), needs_files=bool(choice.manifest.parts)))
            or (config.mode == "simple" and message.topic is not None)
            or (message.menu is not None and not config.has_menu)
        ):
            raise PostError("Choose a topic and message format allowed for this channel", code="forbidden")
        recent = self.index.receipts.count_since(db, "channel", config.id, at - 60)
        if recent >= self.messages_per_minute:
            raise PostError("Wait before sending more messages", code="rate")

    def _check_waiting(self, db: sqlite3.Connection, item: SavedTopic | None, choice: MenuChoice) -> None:
        if item is not None and choice.report is None and item.active and (item.topic.purpose != "follow" or choice.item_message):
            waiting = db.execute(
                "SELECT count(*) FROM letters WHERE source_channel = ? AND source_topic IS ? AND state IN ('new', 'taken')",
                [item.channel.id, item.topic.id],
            ).fetchone()[0]
            if waiting >= self.waiting_per_topic:
                raise PostError("Wait for existing messages to be handled", code="backlog")

    @staticmethod
    def _quoted(db: sqlite3.Connection, channel: str, message: OutsideMessage) -> sqlite3.Row | None:
        # The entry that the message answers, when Legion still knows it.
        if message.answers is None:
            return None
        return db.execute(
            """SELECT entries.* FROM message_ids JOIN entries ON entries.id = message_ids.entry
               WHERE message_ids.channel = ? AND message_ids.topic = ? AND message_ids.id = ?""",
            [channel, message.topic or "", message.answers],
        ).fetchone()

    def _deliver(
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
        if not item.active or not item.usable(addresses) or (follow and not choice.item_message):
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
        has_words = any(character.isalnum() for character in _EMOJI.sub("", manifest.text))
        owner_word = talk and message.own_word and (has_words or any(part.voice for part in manifest.parts))
        order_right = item.order_right(seen_right, message.written_at, at, choice.changed_at) if owner_word else None
        if (
            order_right is not None
            and db.execute(
                "SELECT 1 FROM letters WHERE source_channel = ? AND source_topic IS ? AND source_epoch = ? AND reply_to = ? LIMIT 1",
                [channel, item.topic.id, item.epoch, message.id],
            ).fetchone()
        ):
            order_right = None
        insert_letter(
            db,
            letter_id=pack.id,
            source="",
            source_session="",
            destination=destination,
            message_id=message.id,
            first_line=manifest.first_line,
            digest=pack.digest,
            size=manifest.size,
            at=at,
            reply_to=message.edits,
            quoted_message_id=answer["message_id"] if answer is not None else None,
            reply_session=(answer["session"] if answer is not None else item.last_session) if talk else None,
            source_name=first_line_preview(message.sender or "") or first_line_preview(item.channel.name) or channel,
            source_topic=item,
            authority="order" if order_right else "owner_word" if owner_word else "information",
            order_right=order_right,
            answer_missing=answer_missing,
        )
        return OutsideReceipt(status="accepted", letter_id=pack.id)
