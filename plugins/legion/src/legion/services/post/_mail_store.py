import hashlib
import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from time import time
from typing import Self
from uuid import uuid4

from legion.services.post._envelope import Envelope
from legion.services.post._error import PostError
from legion.services.post._letter import Letter
from legion.services.post._mail_index import MailIndex
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._part import MAX_PACK_BYTES
from legion.services.post._part_stream import PartStream


_RETENTION_SECONDS = 7 * 24 * 60 * 60
_MAX_PAGE = 100


def _check_reference(value: str, label: str) -> None:
    if not value.strip() or len(value) > 256 or not value.isprintable():
        raise PostError(f"Post needs a valid {label}")


# One store per home. The caller holds the host lock for its lifetime.
class MailStore:
    def __init__(self, home: Path, *, clock: Callable[[], float] = time) -> None:
        self._clock = clock
        self._lock = Lock()
        self._closed = False
        self._failed = False
        try:
            self._files = PackFiles(home)
            self._index = MailIndex(self._files.index())
            try:
                for row in self._index.incoming():
                    self._discard_incoming(row["letter_id"], row["part_count"])
                self._cleanup(self._clock() - _RETENTION_SECONDS)
            except BaseException:
                self._index.close()
                raise
        except (OSError, sqlite3.Error):
            raise PostError("Post storage is unavailable", code="unavailable") from None

    def __enter__(self) -> Self:
        return self

    @property
    def available(self) -> bool:
        return not (self._closed or self._failed)

    def __exit__(self, *_error: object) -> None:
        with self._lock:
            self._closed = True
            self._index.close()

    def _cleanup(self, cutoff: float, *, letter_id: str | None = None) -> None:
        for expired in self._index.expire(cutoff, letter_id=letter_id):
            self._files.discard(expired)

    def _discard_incoming(self, letter_id: str, part_count: int) -> None:
        self._files.discard_incoming(letter_id, part_count)
        self._index.forget_incoming(letter_id)

    @contextmanager
    def _operation(self) -> Iterator[float]:
        with self._lock:
            if not self.available:
                raise PostError("Post storage is unavailable", code="unavailable")
            try:
                cutoff = self._clock() - _RETENTION_SECONDS
                self._cleanup(cutoff)
                yield cutoff
            except (OSError, sqlite3.Error):
                self._failed = True
                raise PostError("Post storage is unavailable", code="unavailable") from None

    def _repeat(self, source: Mailbox, destination: Mailbox, message_id: str, reply_to: str | None, digest: str, cutoff: float) -> str | None:
        row = self._index.repeat(source, message_id)
        if row is None:
            return None
        if row["handled_at"] is not None and row["handled_at"] <= cutoff:
            self._cleanup(cutoff, letter_id=row["letter_id"])
            return None
        saved = self._index.envelope(row)
        if not saved.destination.matches(destination) or saved.reply_to != reply_to or row["manifest_digest"] != digest:
            raise PostError("This message ID already names a different letter", code="conflict")
        return saved.letter_id

    def send(self, source: Mailbox, destination: Mailbox, message_id: str, manifest: Manifest, streams: Iterable[PartStream], *, reply_to: str | None = None) -> str:
        _check_reference(message_id, "message ID")
        source, destination = source.resolved(), destination.resolved()
        if reply_to is not None and not re.fullmatch(r"[0-9a-f]{32}", reply_to):
            raise PostError("Letter not found in this mailbox", code="missing")
        manifest = manifest.ordered()
        data = manifest.model_dump_json().encode("utf-8")
        size = len(data) + sum(part.size for part in manifest.parts)
        if size > MAX_PACK_BYTES:
            raise PostError("Post pack exceeds 64 MiB", code="oversized")
        digest = hashlib.sha256(data).hexdigest()
        letter_id = uuid4().hex
        part_count = len(manifest.parts)
        stage = None
        with self._operation() as cutoff:
            repeat = self._repeat(source, destination, message_id, reply_to, digest, cutoff)
            if repeat is None:
                if reply_to is not None:
                    self._index.addressed(source, reply_to, cutoff)
                self._index.check_capacity(source, size)
                stage = self._files.staging_path(letter_id)
                self._index.register(letter_id, source, destination, message_id, reply_to, digest, size, part_count)
        if repeat is not None:
            self._files.receive(manifest, streams, None)
            return repeat

        assert stage is not None
        try:
            self._files.stage(stage, data)
            self._files.receive(manifest, streams, stage)
            with self._operation() as cutoff:
                repeat = self._repeat(source, destination, message_id, reply_to, digest, cutoff)
                if repeat is not None:
                    return repeat
                self._files.publish(stage, letter_id)
                self._index.accept(letter_id, self._clock())
                stage = None
            return letter_id
        except OSError:
            raise PostError("Could not stage the letter pack", code="unavailable") from None
        finally:
            if stage is not None:
                with self._lock:
                    # On shutdown or an index fault, let recovery read the committed state.
                    if not self._closed and not self._failed:
                        try:
                            self._discard_incoming(letter_id, part_count)
                        except (OSError, sqlite3.Error):
                            self._failed = True
                            raise PostError("Could not clean up the letter staging folder", code="unavailable") from None

    def pending(self, mailbox: Mailbox, *, after: int = 0, limit: int = _MAX_PAGE) -> list[Envelope]:
        if not 0 <= after < 2**63 or not 1 <= limit <= _MAX_PAGE:
            raise PostError("Post needs a valid cursor and a page size from 1 to 100")
        with self._operation():
            return self._index.pending(mailbox.resolved(), after, limit)

    def fetch(self, mailbox: Mailbox, letter_id: str) -> Letter:
        with self._operation() as cutoff:
            row = self._index.addressed(mailbox.resolved(), letter_id, cutoff)
            manifest = self._files.read_manifest(row["letter_id"], row["manifest_digest"])
            parts = self._files.read_parts(row["letter_id"], manifest, collect=True)
            return Letter(envelope=self._index.envelope(row), manifest=manifest, parts=parts)

    def confirm_delivery(self, mailbox: Mailbox, letter_id: str, session: str) -> Envelope:
        _check_reference(session, "session reference")
        mailbox = mailbox.resolved()
        with self._operation() as cutoff:
            row = self._index.addressed(mailbox, letter_id, cutoff)
            if row["delivered_at"] is None:
                manifest = self._files.read_manifest(row["letter_id"], row["manifest_digest"])
                self._files.read_parts(row["letter_id"], manifest, collect=False)
                self._index.deliver(letter_id, session, self._clock())
                row = self._index.addressed(mailbox, letter_id, cutoff)
            return self._index.envelope(row)

    def confirm_handling(self, mailbox: Mailbox, letter_id: str, session: str) -> Envelope:
        _check_reference(session, "session reference")
        mailbox = mailbox.resolved()
        with self._operation() as cutoff:
            row = self._index.addressed(mailbox, letter_id, cutoff)
            if row["delivered_at"] is None:
                raise PostError("Confirm delivery before handling the letter", code="conflict")
            if row["handled_at"] is None:
                manifest = self._files.read_manifest(row["letter_id"], row["manifest_digest"])
                self._files.read_parts(row["letter_id"], manifest, collect=False)
                self._index.handle(letter_id, session, self._clock())
                row = self._index.addressed(mailbox, letter_id, cutoff)
            return self._index.envelope(row)
