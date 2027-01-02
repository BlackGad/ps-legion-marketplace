import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path

from legion.core._home import resolve_directory
from legion.services.post._envelope import (
    EmojiNotice,
    Envelope,
    Letter,
    MailView,
)
from legion.services.post._error import PostError
from legion.services.post._mail_index import (
    MailIndex,
    envelope,
    insert_letter,
    may_answer,
    missing_letter,
    previous_version,
)
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import METADATA_LIMIT, Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._part import Attachment
from legion.services.post._reactions import Reactions
from legion.services.post._reader import Reader
from legion.services.post._receipts import fingerprint
from legion.services.post._staged_pack import PackManifest, stage_pack
from legion.services.post._upload import Upload

_PROOF = "legion-proof"
_PROOF_TEXT = "Legion proves that letters work."


def check_message_id(message_id: str) -> None:
    if not message_id.strip() or len(message_id) > 256 or not message_id.isprintable():
        raise PostError("Post needs a valid message ID")


def _conflict(row: sqlite3.Row) -> PostError:
    if row["state"] == "taken":
        holder = f"{row['taken_guardian']}, session {row['taken_session']}"
        return PostError(f"Letter is taken by {holder}", code="conflict")
    message = "Take this letter first." if row["state"] == "new" else "This letter is done. Only the Guardian that finished it can still answer it."
    return PostError(message, code="conflict")


@dataclass(eq=False)
class Letters:
    _index: MailIndex
    _files: PackFiles
    _reactions: Reactions
    _clock: Callable[[], float]

    @contextmanager
    def upload(self, reader: Reader, destination: Mailbox, message_id: str, manifest: Manifest, *, reply_to: str | None = None, planned: bool = False) -> Iterator[Upload]:
        check_message_id(message_id)
        if destination.repository is not None:
            with suppress(OSError, RuntimeError, ValueError):
                destination = destination.model_copy(update={"repository": resolve_directory(destination.repository)})
        prepared = PackManifest.prepare(manifest)
        content = fingerprint(destination.model_dump_json(), reply_to, prepared.digest)
        if not planned and (repeated := self._index.repeat(reader.guardian, message_id, content)):
            upload = Upload(None, prepared.manifest)
            yield upload
            upload.complete()
            upload.letter_id = repeated
            return

        reply_session = None
        if reply_to is not None:
            original = self._addressed(reader, reply_to, self._index.finished_cutoff())
            if not may_answer(original, reader):
                raise _conflict(original)
            if original["source_channel"] is not None or destination.guardian != original["source"]:
                raise PostError("A reply goes to the original sender")
            reply_session = original["source_session"]

        with stage_pack(self._files, prepared) as pack:
            upload = pack.upload
            yield upload
            upload.complete()
            try:
                self._files.publish(pack.folder, pack.id, write_through=planned)
                upload.letter_id = self._index.accept(pack.id, reader, destination, message_id, reply_to, manifest.first_line, pack.digest, manifest.size, self._clock(), content, planned=planned)
            except (PostError, OSError) as error:
                # An uncertain commit leaves the pack for startup recovery.
                if isinstance(error, PostError) and error.code in {"conflict", "missing"}:
                    self._files.release([pack.id])
                elif planned:
                    with suppress(PostError):
                        if self._index.planned_receipt(message_id) != pack.id:
                            self._files.release([pack.id])
                raise
            upload.accepted = upload.letter_id == pack.id
            upload.reply_session = reply_session
            if not upload.accepted:
                self._files.release([pack.id])

    def prove(self) -> None:
        # Writes and reads a letter that no reader can see: its row is never committed.
        # A pack without a row, left by a process that was killed, is removed at the next start.
        prepared = PackManifest.prepare(Manifest(text=_PROOF_TEXT))
        with stage_pack(self._files, prepared) as pack:
            try:
                self._files.publish(pack.folder, pack.id)
                with self._index.transaction() as db:
                    insert_letter(
                        db,
                        letter_id=pack.id,
                        source=_PROOF,
                        source_session=_PROOF,
                        destination=Mailbox(guardian=_PROOF),
                        message_id=pack.id,
                        first_line=prepared.manifest.first_line,
                        digest=pack.digest,
                        size=prepared.manifest.size,
                        at=self._clock(),
                    )
                    row = db.execute("SELECT manifest_digest FROM letters WHERE letter_id = ?", [pack.id]).fetchone()
                    db.rollback()
                self._files.manifest(pack.id, row["manifest_digest"])
            finally:
                self._files.release([pack.id])

    def waiting(self, reader: Reader, *, after: int = 0, limit: int = 100, view: MailView = "all") -> list[Envelope]:
        if not 0 <= after < 2**63 or not 1 <= limit <= 100:
            raise PostError("Post needs a valid cursor and a page size from 1 to 100")
        mailboxes = json.dumps(reader.mailboxes)
        self._index.release_deleted()
        return [envelope(row) for row in self._index.waiting(reader, mailboxes, after, limit, view)]

    def mail_groups(self, reader: Reader, repository: Path | None) -> dict[str, list[Envelope]]:
        groups: dict[str, list[Envelope]] = {"own": [], "new": [], "others": []}
        key = Mailbox(repository=repository).key if repository is not None else None
        mailboxes = json.dumps([key] if key else reader.mailboxes)
        self._index.release_deleted()
        for row in self._index.waiting(reader, mailboxes, 0, -1, "all"):
            if key is not None and row["destination_key"] != key:
                continue
            name = "new" if row["state"] == "new" else "own" if row["taken_session"] == reader.session else "others"
            groups[name].append(envelope(row))
        return groups

    @staticmethod
    def _visible(reader: Reader, row: sqlite3.Row, *, release: bool = False) -> bool:
        # Every session of a Guardian sees what it finished, to answer it after the finishing session is gone.
        own = row["taken_guardian"] == reader.guardian and (release or row["state"] == "done")
        return own or row["taken_session"] == reader.session or row["destination_key"] in reader.mailboxes

    def _addressed(self, reader: Reader, letter_id: str, cutoff: float, *, release: bool = False) -> sqlite3.Row:
        row = self._index.lookup(letter_id, cutoff)
        if row is None:
            raise missing_letter()
        if not self._visible(reader, row, release=release):
            if row["taken_guardian"] == reader.guardian:
                raise PostError("Read the place for this letter first.", code="missing")
            raise missing_letter()
        row = self._index.current(row)
        if row is None or not self._visible(reader, row, release=release):
            raise missing_letter()
        return row

    def fetch(self, reader: Reader, letter_id: str, *, show_emojis: bool = True) -> Letter:
        cutoff = self._index.finished_cutoff()
        row = self._addressed(reader, letter_id, cutoff)
        return self._letter(reader, row, self._files.manifest(letter_id, row["manifest_digest"]), cutoff, show_emojis=show_emojis)

    def _letter(self, reader: Reader, row: sqlite3.Row, manifest: Manifest, cutoff: float, *, show_emojis: bool = True) -> Letter:
        item = envelope(row)
        text = None
        if item.edits is not None:
            with suppress(PostError):
                with self._index.connection() as db:
                    previous = previous_version(db, row["source_channel"], row["source_topic"], row["source_epoch"], item.edits, cutoff, before=item.sequence)
                if previous is not None and previous["destination_key"] == row["destination_key"]:
                    text = self._files.manifest(previous["letter_id"], previous["manifest_digest"]).text
        return Letter(envelope=item, manifest=manifest, previous_text=text, owner_emojis=self._owner_emojis(reader, item) if show_emojis else [])

    def _owner_emojis(self, reader: Reader, item: Envelope) -> list[EmojiNotice]:
        if item.source_channel is None:
            return []
        with self._index.transaction() as db:
            target = self._reactions.topics.topic(db, item.source_channel, item.source_topic)
            if target is None or target.resting:
                return []
            rows = db.execute(
                """SELECT entries.id, entries.emoji, entries.pack, outgoing_packs.digest FROM entries
                   JOIN outgoing_packs ON outgoing_packs.id = entries.pack
                   WHERE channel = ? AND topic = ? AND guardian = ? AND emoji IS NOT NULL AND kind IN ('message', 'reply')
                   ORDER BY entries.rowid""",
                [item.source_channel, item.source_topic or "", reader.guardian],
            ).fetchall()
            db.executemany("UPDATE entries SET emoji = NULL WHERE id = ?", ([row["id"]] for row in rows))
        # The previews are files: read them after the write lock is released.
        notices = []
        for row in rows:
            with suppress(PostError):
                preview = self._files.manifest(row["pack"], row["digest"]).first_line
                notices.append(EmojiNotice(emoji=row["emoji"], message=preview))
        return notices

    def attachment(self, reader: Reader, letter_id: str, part_id: str) -> Attachment:
        row = self._addressed(reader, letter_id, self._index.finished_cutoff())
        manifest = self._files.manifest(letter_id, row["manifest_digest"])
        return self._files.attachment(letter_id, manifest, part_id)

    def take(self, reader: Reader, letter_id: str) -> Letter:
        cutoff = self._index.finished_cutoff()
        row = self._addressed(reader, letter_id, cutoff)
        manifest = self._files.manifest(letter_id, row["manifest_digest"])
        channel = row["source_channel"]
        addresses = self._reactions.topics.addresses(channel) if channel is not None else None
        at = self._clock()
        with self._index.transaction() as db:
            saved = self._index.take(db, letter_id, reader, at)
            sign = saved is not None and addresses is not None and self._reactions.acknowledge(db, reader.guardian, saved, addresses, at)
        if sign and channel is not None:
            self._reactions.entries.signal(channel)
        if saved is None:
            saved = self._addressed(reader, letter_id, cutoff)
            if saved["state"] != "taken" or saved["taken_session"] != reader.session:
                raise _conflict(saved)
        return self._letter(reader, saved, manifest, cutoff)

    def put_back(self, reader: Reader, letter_id: str, taken_at: float) -> Envelope:
        cutoff = self._index.finished_cutoff()
        row = self._addressed(reader, letter_id, cutoff, release=True)
        if row["taken_at"] != taken_at:
            return envelope(row)
        if row["taken_guardian"] != reader.guardian:
            raise _conflict(row)
        saved = self._index.put_back(letter_id, reader.guardian, taken_at, self._clock())
        return envelope(saved if saved is not None else self._addressed(reader, letter_id, cutoff, release=True))

    def finish(self, reader: Reader, letter_id: str, note: str | None = None) -> Envelope:
        if note is not None and len(note.encode("utf-8")) > METADATA_LIMIT:
            raise PostError("Post metadata exceeds 64 MiB")
        cutoff = self._index.finished_cutoff()
        row = self._addressed(reader, letter_id, cutoff)
        if row["taken_session"] != reader.session:
            raise _conflict(row)
        saved = self._index.finish(letter_id, reader.guardian, reader.session, self._clock(), note)
        if saved is None:
            saved = self._addressed(reader, letter_id, cutoff)
            if saved["state"] != "done" or saved["taken_session"] != reader.session:
                raise _conflict(saved)
        return envelope(saved)

    def react(self, reader: Reader, letter_id: str, emoji: str) -> None:
        row = self._addressed(reader, letter_id, self._index.finished_cutoff())
        self._reactions.put(reader.guardian, reader.session, row, emoji)
