import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, suppress
from pathlib import Path
from time import time
from typing import Literal, Self

from legion.core._home import resolve_directory
from legion.services.post._channel_mailbox import ChannelMailbox, LetterNotice
from legion.services.post._outgoing import KEEP_SECONDS, Outgoing
from legion.services.post._topic_catalog import TopicCatalog
from legion.services.post._topic_post import TopicPost
from legion.services.post._attachment import Attachment
from legion.services.post._envelope import Envelope, MailView
from legion.services.post._error import PostError, storage_error
from legion.services.post._inbox_models import InboxRow, InboxSelection
from legion.services.post._letter import Letter
from legion.services.post._mail_index import MailIndex, envelope
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import METADATA_LIMIT, Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._reader import Reader
from legion.services.post._staged_pack import PackManifest, stage_pack
from legion.services.post._upload import Upload


def _missing() -> PostError:
    return PostError("Letter not found in this mailbox", code="missing")


def _conflict(row: sqlite3.Row) -> PostError:
    if row["state"] == "taken":
        holder = f"{row['taken_guardian']}, session {row['taken_session']}"
        return PostError(f"Letter is taken by {holder}", code="conflict")
    message = "Take this letter first." if row["state"] == "new" else "This letter is done. Send a new letter instead."
    return PostError(message, code="conflict")


class MailStore:
    def __init__(
        self,
        home: Path,
        *,
        session_exists: Callable[[str], bool],
        clock: Callable[[], float] = time,
        guardian_exists: Callable[[str], bool] = lambda _: True,
        repository_root: Callable[[Path], Path] = resolve_directory,
        letter_notice: LetterNotice = lambda *_: None,
        entries_ready: Callable[[str], None] = lambda _: None,
    ) -> None:
        self._clock = clock
        self._session_exists = session_exists
        try:
            self._files = PackFiles(home)
            self._index = MailIndex(self._files.index(), has_packs=self._files.has_packs())
            self._files.recover(self._index.letter_ids())
            self.catalog = TopicCatalog(self._index, clock, guardian_exists, repository_root, entries_ready)
            self.outgoing = Outgoing(self._index, self._files, self.catalog, clock)
            self.topics = TopicPost(self._index, self._files, self.catalog, clock, self.outgoing)
            self.channel = ChannelMailbox(self._index, self._files, self.catalog, clock, self.outgoing, letter_notice)
            self.maintain()
        except OSError as error:
            raise storage_error(error) from None

    def __enter__(self) -> Self:
        return self

    @property
    def available(self) -> bool:
        return self._index.available

    def __exit__(self, *_error: object) -> None:
        self._index.available = False

    def maintain(self) -> None:
        if self.available:
            self.outgoing.maintain()
            self._cleanup()

    def _cleanup(self) -> float:
        if not self.available:
            raise PostError("Post storage is unavailable", code="unavailable")
        cutoff = self._clock() - KEEP_SECONDS
        if letter_id := self._index.expire(cutoff):
            # Leave the row for recovery if Windows has the pack open.
            with suppress(OSError, PostError):
                self._files.discard(letter_id)
                self._index.forget(letter_id)
        return cutoff

    @contextmanager
    def upload(self, reader: Reader, destination: Mailbox, message_id: str, manifest: Manifest, *, reply_to: str | None = None) -> Iterator[Upload]:
        if not message_id.strip() or len(message_id) > 256 or not message_id.isprintable():
            raise PostError("Post needs a valid message ID")
        if destination.repository is not None:
            with suppress(OSError, RuntimeError, ValueError):
                destination = destination.model_copy(update={"repository": resolve_directory(destination.repository)})
        prepared = PackManifest.prepare(manifest)
        cutoff = self._cleanup()
        receipt = self._index.inbox.deleted(reader.guardian, message_id, cutoff)
        if receipt is None and (repeat := self._index.repeat(reader.guardian, message_id, cutoff)):
            receipt = self._index.receipt(repeat, destination, reply_to, prepared.digest)
        if receipt is not None:
            upload = Upload(None, prepared.manifest)
            yield upload
            upload.complete()
            upload.letter_id = receipt
            return

        reply_session = None
        if reply_to is not None:
            original = self._addressed(reader, reply_to, cutoff)
            if original["state"] != "taken" or original["taken_session"] != reader.session:
                raise _conflict(original)
            if original["source_channel"] is not None or destination.guardian != original["source"]:
                raise PostError("A reply goes to the original sender")
            reply_session = original["source_session"]

        with stage_pack(self._files, prepared) as pack:
            upload = pack.upload
            yield upload
            upload.complete()
            self._files.publish(pack.folder, pack.id)
            try:
                upload.letter_id = self._index.accept(pack.id, reader, destination, message_id, reply_to, manifest.first_line, pack.digest, self._clock(), cutoff)
            except PostError as error:
                # An uncertain commit leaves the pack for startup recovery.
                if error.code == "conflict":
                    with suppress(OSError):
                        self._files.discard(pack.id)
                raise
            upload.accepted = upload.letter_id == pack.id
            upload.reply_session = reply_session
            if not upload.accepted:
                with suppress(OSError):
                    self._files.discard(pack.id)

    def waiting(self, reader: Reader, *, after: int = 0, limit: int = 100, view: MailView = "all") -> list[Envelope]:
        if not 0 <= after < 2**63 or not 1 <= limit <= 100:
            raise PostError("Post needs a valid cursor and a page size from 1 to 100")
        self._cleanup()
        result: list[Envelope] = []
        mailboxes = json.dumps(reader.mailboxes)
        while len(result) < limit:
            rows = self._index.waiting(reader, mailboxes, after, limit, view)
            for row in rows:
                after = row["sequence"]
                current = self._current(row)
                if current is None or current["state"] == "done":
                    continue
                if view == "waiting" and current["state"] != "new":
                    continue
                if view in ("taken", "others") and current["state"] != "taken":
                    continue
                if not self._visible(reader, current, release=view in ("all", "others")):
                    continue
                result.append(envelope(current))
                if len(result) == limit:
                    break
            if len(rows) < limit:
                break
        return result

    def _current(self, row: sqlite3.Row) -> sqlite3.Row | None:
        try:
            missing = row["state"] == "taken" and not self._session_exists(row["taken_session"])
        except OSError as error:
            raise storage_error(error) from None
        except ValueError:
            raise PostError("Post could not check the letter's session", code="unavailable") from None
        if missing:
            self._index.release_missing(row["letter_id"], row["taken_session"])
            return self._index.lookup(row["letter_id"])
        return row

    @staticmethod
    def _visible(reader: Reader, row: sqlite3.Row, *, release: bool = False) -> bool:
        return row["taken_session"] == reader.session or row["destination_key"] in reader.mailboxes or (release and row["taken_guardian"] == reader.guardian)

    def _addressed(self, reader: Reader, letter_id: str, cutoff: float, *, release: bool = False) -> sqlite3.Row:
        row = self._index.lookup(letter_id)
        if row is None or (row["done_at"] is not None and row["done_at"] <= cutoff):
            raise _missing()
        if not self._visible(reader, row, release=release):
            if row["taken_guardian"] == reader.guardian:
                raise PostError("Read the place for this letter first.", code="missing")
            raise _missing()
        row = self._current(row)
        if row is None or not self._visible(reader, row, release=release):
            raise _missing()
        return row

    def fetch(self, reader: Reader, letter_id: str) -> Letter:
        row = self._addressed(reader, letter_id, self._cleanup())
        return Letter(envelope=envelope(row), manifest=self._files.manifest(letter_id, row["manifest_digest"]))

    def attachment(self, reader: Reader, letter_id: str, part_id: str) -> Attachment:
        row = self._addressed(reader, letter_id, self._cleanup())
        manifest = self._files.manifest(letter_id, row["manifest_digest"])
        return self._files.attachment(letter_id, manifest, part_id)

    def take(self, reader: Reader, letter_id: str) -> Letter:
        cutoff = self._cleanup()
        row = self._addressed(reader, letter_id, cutoff)
        manifest = self._files.manifest(letter_id, row["manifest_digest"])
        saved = self._index.take(letter_id, reader.guardian, reader.session, reader.conversation, self._clock())
        if saved is None:
            saved = self._addressed(reader, letter_id, cutoff)
            if saved["state"] != "taken" or saved["taken_session"] != reader.session:
                raise _conflict(saved)
        return Letter(envelope=envelope(saved), manifest=manifest)

    def put_back(self, reader: Reader, letter_id: str, taken_at: float) -> Envelope:
        cutoff = self._cleanup()
        row = self._addressed(reader, letter_id, cutoff, release=True)
        if row["taken_at"] != taken_at:
            return envelope(row)
        if row["taken_guardian"] != reader.guardian:
            raise _conflict(row)
        saved = self._index.put_back(letter_id, reader.guardian, taken_at)
        return envelope(saved if saved is not None else self._addressed(reader, letter_id, cutoff, release=True))

    def finish(self, reader: Reader, letter_id: str, note: str | None = None) -> Envelope:
        if note is not None and len(note.encode("utf-8")) > METADATA_LIMIT:
            raise PostError("Post metadata exceeds 64 MiB")
        cutoff = self._cleanup()
        row = self._addressed(reader, letter_id, cutoff)
        if row["taken_session"] != reader.session:
            raise _conflict(row)
        saved = self._index.finish(letter_id, reader.guardian, reader.session, self._clock(), note)
        if saved is None:
            saved = self._addressed(reader, letter_id, cutoff)
            if saved["state"] != "done" or saved["taken_session"] != reader.session:
                raise _conflict(saved)
        return envelope(saved)

    def inbox_envelopes(self, *, finished: bool = False, reply_to: str | None = None, letter_id: str | None = None) -> list[Envelope]:
        cutoff = self._cleanup()
        rows = self._index.inbox.rows(cutoff, finished=finished, reply_to=reply_to) if letter_id is None else [self._index.inbox.row(letter_id, cutoff)]
        return [envelope(current) for row in rows if row is not None if (current := self._inbox_current(row, cutoff)) is not None]

    def _inbox_current(self, row: sqlite3.Row, cutoff: float) -> sqlite3.Row | None:
        current = self._current(row)
        if current is row or current is None:
            return current
        return self._index.inbox.row(row["letter_id"], cutoff)

    def _inbox_row(self, letter_id: str) -> sqlite3.Row:
        cutoff = self._cleanup()
        row = self._index.inbox.row(letter_id, cutoff)
        if row is not None and (current := self._inbox_current(row, cutoff)) is not None:
            return current
        raise _missing()

    def inbox_letter(self, letter_id: str) -> Letter:
        row = self._inbox_row(letter_id)
        return Letter(envelope=envelope(row), manifest=self._files.manifest(row["letter_id"], row["manifest_digest"]))

    def inbox_attachment(self, selection: InboxSelection, part_id: str) -> Attachment:
        letter = self.inbox_letter(selection.letter_id)
        if letter.envelope.revision != selection.revision:
            raise PostError("The letter changed. Review it before opening its file.", code="conflict")
        return self._files.attachment(selection.letter_id, letter.manifest, part_id)

    def inbox_damaged(self, letter: Letter) -> list[str]:
        damaged = []
        for part in letter.manifest.parts:
            try:
                attachment = self._files.attachment(letter.envelope.letter_id, letter.manifest, part.part_id)
                with attachment.stream as stream:
                    digest = hashlib.sha256()
                    for chunk in iter(lambda: stream.read(128 * 1024), b""):
                        digest.update(chunk)
                    if digest.hexdigest() != part.digest:
                        damaged.append(part.part_id)
            except (OSError, PostError):
                damaged.append(part.part_id)
        return damaged

    def inbox_size(self, rows: Sequence[InboxRow]) -> int:
        total = 0
        for row in rows:
            try:
                manifest = self.inbox_letter(row.letter_id).manifest
            except PostError:
                continue
            total += len(manifest.text.encode()) + sum(part.size for part in manifest.parts)
        return total

    def inbox_change(self, selection: InboxSelection, action: Literal["give", "put_back", "delete"], guardian: str | None = None) -> bool:
        if action == "delete":
            return self._inbox_delete([selection])
        if action == "give" and guardian is None:
            raise PostError("Choose a Guardian")
        return self._index.inbox.move(selection, Mailbox(guardian=guardian) if action == "give" else None, self._clock())

    def inbox_delete_finished(self, selections: Sequence[InboxSelection]) -> bool:
        return self._inbox_delete(selections, finished=True)

    def _inbox_delete(self, selections: Sequence[InboxSelection], *, finished: bool = False) -> bool:
        cutoff = self._cleanup()
        if not self._index.inbox.delete(selections, self._clock(), cutoff, finished=finished):
            return False
        for selection in selections:
            try:
                self._files.discard(selection.letter_id)
                self._index.forget(selection.letter_id)
            except OSError:
                # The index already hides the pack. Cleanup retries if Windows holds an open file.
                continue
        return True
