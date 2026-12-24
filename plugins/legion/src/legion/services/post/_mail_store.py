import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from time import time
from typing import BinaryIO, Self
from uuid import uuid4

from legion.core._home import resolve_directory

from legion.services.post._envelope import Envelope
from legion.services.post._error import PostError, storage_error
from legion.services.post._letter import Letter
from legion.services.post._mail_index import MailIndex, envelope
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._reader import Reader
from legion.services.post._upload import Upload


_RETENTION_SECONDS = 3 * 24 * 60 * 60


def _missing() -> PostError:
    return PostError("Letter not found in this mailbox", code="missing")


def _conflict(row: sqlite3.Row) -> PostError:
    if row["state"] == "taken":
        holder = f"{row['taken_guardian']}, session {row['taken_session']}"
        return PostError(f"Letter is taken by {holder}", code="conflict")
    return PostError(f"Letter is {row['state']}", code="conflict")


class MailStore:
    def __init__(self, home: Path, *, session_exists: Callable[[str], bool], clock: Callable[[], float] = time) -> None:
        self._clock = clock
        self._session_exists = session_exists
        self._closed = False
        try:
            self._files = PackFiles(home)
            self._index = MailIndex(self._files.index())
            for row in self._index.incoming():
                self._discard(row["letter_id"], row["part_count"], incoming=True)
            self._cleanup()
        except OSError as error:
            raise storage_error(error) from None

    def __enter__(self) -> Self:
        return self

    @property
    def available(self) -> bool:
        return not self._closed and self._index.available

    def __exit__(self, *_error: object) -> None:
        self._closed = True

    def _cleanup(self, letter_id: str | None = None) -> float:
        if not self.available:
            raise PostError("Post storage is unavailable", code="unavailable")
        cutoff = self._clock() - _RETENTION_SECONDS
        for row in self._index.expire(cutoff, letter_id=letter_id):
            self._discard(row["letter_id"], row["part_count"])
        return cutoff

    def _discard(self, letter_id: str, part_count: int, *, incoming: bool = False) -> None:
        # Keep the row for recovery when Windows has the pack open or cleanup fails.
        with suppress(OSError, PostError):
            self._files.discard(letter_id, part_count, incoming=incoming)
            self._index.forget(letter_id)

    @contextmanager
    def upload(self, reader: Reader, destination: Mailbox, message_id: str, manifest: Manifest, *, reply_to: str | None = None) -> Iterator[Upload]:
        if not message_id.strip() or len(message_id) > 256 or not message_id.isprintable():
            raise PostError("Post needs a valid message ID")
        if destination.repository is not None:
            destination = destination.model_copy(update={"repository": resolve_directory(destination.repository)})
        manifest = manifest.ordered()
        data = manifest.model_dump_json().encode()
        digest = hashlib.sha256(data).hexdigest()
        cutoff = self._cleanup()
        repeat = self._index.repeat(reader.guardian, message_id)
        if repeat is not None and repeat["done_at"] is not None and repeat["done_at"] <= cutoff:
            self._cleanup(repeat["letter_id"])
            repeat = self._index.repeat(reader.guardian, message_id)
        if repeat is not None:
            if repeat["destination"] != destination.model_dump_json() or repeat["reply_to"] != reply_to or repeat["manifest_digest"] != digest:
                raise PostError("This message ID already names a different letter", code="conflict")
            upload = Upload(None, manifest)
            yield upload
            upload.complete()
            upload.letter_id = repeat["letter_id"]
            return

        if reply_to is not None:
            original = self._addressed(reader, reply_to, cutoff)
            if original["state"] != "taken" or original["taken_session"] != reader.session:
                raise _conflict(original)
            if destination.guardian != original["source"]:
                raise PostError("A reply goes to the original sender")

        letter_id = uuid4().hex
        count = len(manifest.parts)
        registered = False
        accepted = False
        try:
            stage = self._files.staging_path(letter_id)
            self._index.register(letter_id, reader.guardian, destination, message_id, reply_to, digest, count)
            registered = True
            self._files.stage(stage, data)
            upload = Upload(stage, manifest)
            try:
                yield upload
                upload.complete()
            finally:
                upload.close()
            self._files.publish(stage, letter_id)
            upload.letter_id = self._index.accept(letter_id, self._clock(), reader.session)
            accepted = upload.letter_id == letter_id
        except OSError as error:
            raise storage_error(error) from None
        finally:
            # After an ambiguous commit failure, leave an accepted pack intact.
            if registered and not accepted:
                with suppress(PostError):
                    if self._index.is_incoming(letter_id):
                        self._discard(letter_id, count, incoming=True)

    def waiting(self, reader: Reader, *, after: int = 0, limit: int = 100) -> list[Envelope]:
        if not 0 <= after < 2**63 or not 1 <= limit <= 100:
            raise PostError("Post needs a valid cursor and a page size from 1 to 100")
        self._cleanup()
        rows = self._index.waiting(json.dumps(reader.mailboxes), after, limit)
        return [envelope(current) for row in rows if (current := self._current(row)) is not None and current["state"] != "done"]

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

    def _addressed(self, reader: Reader, letter_id: str, cutoff: float, *, holder: bool = False) -> sqlite3.Row:
        row = self._index.lookup(letter_id)
        if row is None or (row["done_at"] is not None and row["done_at"] <= cutoff):
            raise _missing()
        visible = row["destination_key"] in reader.mailboxes
        if not visible and not (holder and row["taken_guardian"] == reader.guardian):
            raise _missing()
        row = self._current(row)
        if row is None or (not visible and row["taken_guardian"] != reader.guardian):
            raise _missing()
        return row

    def fetch(self, reader: Reader, letter_id: str) -> Letter:
        row = self._addressed(reader, letter_id, self._cleanup())
        return Letter(envelope=envelope(row), manifest=self._files.manifest(letter_id, row["manifest_digest"]))

    def attachment(self, reader: Reader, letter_id: str, part_id: str) -> BinaryIO:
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

    def put_back(self, reader: Reader, letter_id: str) -> None:
        cutoff = self._cleanup()
        self._addressed(reader, letter_id, cutoff, holder=True)
        if not self._index.put_back(letter_id, reader.guardian):
            row = self._addressed(reader, letter_id, cutoff)
            if row["state"] != "new":
                raise _conflict(row)

    def finish(self, reader: Reader, letter_id: str, note: str | None = None) -> Envelope:
        cutoff = self._cleanup()
        row = self._addressed(reader, letter_id, cutoff, holder=True)
        if row["taken_session"] != reader.session:
            raise _conflict(row)
        saved = self._index.finish(letter_id, reader.guardian, reader.session, self._clock(), note)
        if saved is None:
            saved = self._addressed(reader, letter_id, cutoff, holder=True)
            if saved["state"] != "done" or saved["taken_session"] != reader.session:
                raise _conflict(saved)
        return envelope(saved)
