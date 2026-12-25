import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from functools import cache
from pathlib import Path
from time import time
from typing import Literal, Self

from ps.di import DI

from legion.core._home import resolve_directory
from legion.core._settings_io import finished_letter_days
from legion.services.post._attachment import Attachment
from legion.services.post._channel_mailbox import ChannelMailbox, LetterNotice
from legion.services.post._channels import Channels
from legion.services.post._delivery import Delivery
from legion.services.post._entries import Entries
from legion.services.post._envelope import Envelope, MailView
from legion.services.post._error import PostError, storage_error
from legion.services.post._history import History
from legion.services.post._inbox_models import (
    ATTENTION_SECONDS,
    ExpiringLetters,
    InboxAttention,
    InboxSelection,
)
from legion.services.post._letter import Letter
from legion.services.post._mail_group import MailGroup
from legion.services.post._mail_index import MailIndex, envelope
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import METADATA_LIMIT, Manifest
from legion.services.post._order_rights import OrderRights
from legion.services.post._pack_files import PackFiles
from legion.services.post._post import Post
from legion.services.post._program_keys import ProgramKeys
from legion.services.post._queue import Queue
from legion.services.post._reactions import Reactions
from legion.services.post._reader import Reader
from legion.services.post._receipts import Receipts, fingerprint
from legion.services.post._staged_pack import PackManifest, stage_pack
from legion.services.post._topic_post import TopicPost
from legion.services.post._topics import Topics
from legion.services.post._upload import Upload

# Maintenance deletes this many at a time, so a long backlog leaves room for other calls.
CLEANUP_BATCH = 200
_DAY_SECONDS = 24 * 60 * 60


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
        messages_per_minute: int = 60,
        waiting_per_topic: int = 1000,
    ) -> None:
        self._clock = clock
        self._home = home
        self._session_exists = session_exists
        try:
            self._files = PackFiles(home)
            self._index = MailIndex(self._files.index(), Receipts(clock), has_packs=PackFiles.has_packs(self._files.root))
            self._files.recover(self._index.letter_ids())
            entries = Entries(entries_ready)
            self.topics = Topics(self._index, clock, guardian_exists, repository_root, Channels.channel, entries)
            self.channels = Channels(self._index, self.topics, clock, entries)
            self.keys = ProgramKeys(self._index, self.channels, clock)
            self.orders = OrderRights(self._index, self.topics, clock)
            self.queue = Queue(self._index, self._files, self.channels, self.topics, clock, entries)
            self.delivery = Delivery(self._index, self._files, self.channels, self.topics, self.queue, clock, entries)
            self.history = History(self._index, self.channels, self.topics, self.queue, clock, entries)
            self.reactions = Reactions(self._index, self.channels, self.topics, clock, entries)
            self.topic_post = TopicPost(self._index, self._files, self.topics, clock, self.history, entries)
            self.channel = ChannelMailbox(self._index, self._files, self.channels, self.topics, clock, letter_notice, messages_per_minute=messages_per_minute, waiting_per_topic=waiting_per_topic)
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
            self.queue.maintain()
            self._files.retry_released(CLEANUP_BATCH)
            for letter_id in self._index.clean(self._finished_cutoff, CLEANUP_BATCH):
                self._files.release(letter_id)

    def finished_days(self) -> int | None:
        return finished_letter_days(self._home)

    def _cutoff(self, days: int) -> float:
        return self._clock() - days * _DAY_SECONDS

    # A letter finished at or before this time is over. While the owner's number is unknown, none is.
    def _finished_cutoff(self) -> float:
        days = self.finished_days()
        return float("-inf") if days is None else self._cutoff(days)

    @contextmanager
    def upload(self, reader: Reader, destination: Mailbox, message_id: str, manifest: Manifest, *, reply_to: str | None = None) -> Iterator[Upload]:
        if not message_id.strip() or len(message_id) > 256 or not message_id.isprintable():
            raise PostError("Post needs a valid message ID")
        if destination.repository is not None:
            with suppress(OSError, RuntimeError, ValueError):
                destination = destination.model_copy(update={"repository": resolve_directory(destination.repository)})
        prepared = PackManifest.prepare(manifest)
        content = fingerprint(destination.model_dump_json(), reply_to, prepared.digest)
        if repeated := self._index.repeat(reader.guardian, message_id, content):
            upload = Upload(None, prepared.manifest)
            yield upload
            upload.complete()
            upload.letter_id = repeated
            return

        reply_session = None
        if reply_to is not None:
            original = self._addressed(reader, reply_to, self._finished_cutoff())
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
                upload.letter_id = self._index.accept(pack.id, reader, destination, message_id, reply_to, manifest.first_line, pack.digest, manifest.size, self._clock(), content)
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

    def mail_groups(self, reader: Reader, repository: Path | None) -> dict[str, MailGroup]:
        groups = {name: MailGroup() for name in ("own", "new", "others")}
        key = Mailbox(repository=repository).key if repository is not None else None
        mailboxes = json.dumps([key] if key else reader.mailboxes)
        session_exists = cache(self._session_exists)
        for saved in self._index.waiting(reader, mailboxes, 0, -1, "all"):
            if key is not None and saved["destination_key"] != key:
                continue
            row = self._current(saved, session_exists) if saved["state"] == "taken" else saved
            if row is None or (row is not saved and (row["state"] == "done" or not self._visible(reader, row, release=True))):
                continue
            group = groups["new" if row["state"] == "new" else "own" if row["taken_session"] == reader.session else "others"]
            group.count += 1
            if len(group.letters) < 5:
                group.letters.append(envelope(row))
        return groups

    def _current(self, row: sqlite3.Row, session_exists: Callable[[str], bool] | None = None) -> sqlite3.Row | None:
        try:
            missing = row["state"] == "taken" and not (session_exists or self._session_exists)(row["taken_session"])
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
        row = self._addressed(reader, letter_id, self._finished_cutoff())
        return Letter(envelope=envelope(row), manifest=self._files.manifest(letter_id, row["manifest_digest"]))

    def attachment(self, reader: Reader, letter_id: str, part_id: str) -> Attachment:
        row = self._addressed(reader, letter_id, self._finished_cutoff())
        manifest = self._files.manifest(letter_id, row["manifest_digest"])
        return self._files.attachment(letter_id, manifest, part_id)

    def take(self, reader: Reader, letter_id: str) -> Letter:
        cutoff = self._finished_cutoff()
        row = self._addressed(reader, letter_id, cutoff)
        manifest = self._files.manifest(letter_id, row["manifest_digest"])
        saved = self._index.take(letter_id, reader.guardian, reader.session, reader.conversation, self._clock())
        if saved is None:
            saved = self._addressed(reader, letter_id, cutoff)
            if saved["state"] != "taken" or saved["taken_session"] != reader.session:
                raise _conflict(saved)
        return Letter(envelope=envelope(saved), manifest=manifest)

    def put_back(self, reader: Reader, letter_id: str, taken_at: float) -> Envelope:
        cutoff = self._finished_cutoff()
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
        cutoff = self._finished_cutoff()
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
        row = self._addressed(reader, letter_id, self._finished_cutoff())
        self.reactions.put(reader.guardian, reader.session, row, emoji)

    def inbox_envelopes(self, *, finished: bool = False, reply_to: str | None = None, letter_id: str | None = None) -> list[Envelope]:
        cutoff = self._finished_cutoff()
        if letter_id is None:
            rows = self._index.inbox.rows(cutoff, finished=finished, reply_to=reply_to)
        else:
            row = self._inbox_row(letter_id, cutoff)
            rows = [row] if row is not None else []
        return [envelope(current) for row in rows if (current := self._current(row)) is not None]

    def _inbox_row(self, letter_id: str, cutoff: float) -> sqlite3.Row | None:
        row = self._index.lookup(letter_id)
        return row if row is not None and (row["done_at"] is None or row["done_at"] > cutoff) else None

    def inbox_letter(self, letter_id: str) -> Letter:
        row = self._inbox_row(letter_id, self._finished_cutoff())
        if row is None or (row := self._current(row)) is None:
            raise _missing()
        return Letter(envelope=envelope(row), manifest=self._files.manifest(letter_id, row["manifest_digest"]))

    def inbox_attachment(self, letter_id: str, part_id: str) -> Attachment:
        return self._files.attachment(letter_id, self.inbox_letter(letter_id).manifest, part_id)

    def inbox_ids(self, known: Callable[[Mailbox], bool]) -> InboxAttention:
        before = self._clock() - ATTENTION_SECONDS
        destinations: dict[str, bool] = {}
        sessions: dict[str, bool] = {}
        ids: list[str] = []
        count = 0
        for row in self._index.inbox.attention():
            key = row["destination_key"]
            if key not in destinations:
                destinations[key] = bool(key) and known(Mailbox.model_validate_json(row["destination"]))
            needs_owner = not destinations[key] or (row["taken_at"] is not None and row["taken_at"] <= before)
            if not needs_owner and row["waiting_since"] <= before:
                session = row["taken_session"]
                if session and session not in sessions:
                    sessions[session] = self._session_exists(session)
                needs_owner = not session or not sessions[session]
            if needs_owner:
                count += 1
                if len(ids) < 5:
                    ids.append(row["letter_id"])
        return InboxAttention(count, ids)

    def inbox_expiring(self, days: int) -> ExpiringLetters:
        return self._index.inbox.expiring(self._finished_cutoff(), self._cutoff(days))

    def inbox_change(self, selection: InboxSelection, action: Literal["give", "put_back", "delete"], guardian: str | None = None) -> bool:
        if action == "delete":
            return self._inbox_delete(selection=selection)
        if action == "give" and guardian is None:
            raise PostError("Choose a Guardian")
        return self._index.inbox.move(selection, Mailbox(guardian=guardian) if action == "give" else None, self._clock())

    def inbox_delete_finished(self, oldest: float, read_at: float) -> bool:
        return self._inbox_delete(oldest=oldest, read_at=read_at)

    def _inbox_delete(self, *, selection: InboxSelection | None = None, oldest: float = 0, read_at: float = 0) -> bool:
        ids = self._index.inbox.delete(self._finished_cutoff(), selection=selection, oldest=oldest, read_at=read_at)
        for letter_id in ids:
            self._files.release(letter_id)
        return bool(ids)


def register_post(
    container: DI,
    home: Path,
    session_exists: Callable[[str], bool],
    *,
    guardian_exists: Callable[[str], bool] = lambda _: True,
    repository_root: Callable[[Path], Path] = resolve_directory,
    letter_notice: LetterNotice = lambda *_: None,
    entries_ready: Callable[[str], None] = lambda _: None,
) -> None:
    def open_post() -> Iterator[Post]:
        with MailStore(home, session_exists=session_exists, guardian_exists=guardian_exists, repository_root=repository_root, letter_notice=letter_notice, entries_ready=entries_ready) as post:
            yield post

    container.register(Post).factory(open_post)
