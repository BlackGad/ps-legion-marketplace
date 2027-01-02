import errno
import logging
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timezone
from pathlib import Path
from typing import overload
from uuid import uuid4

from legion.services.post._envelope import LETTER_ID
from legion.services.post._error import PostError, storage_error
from legion.services.post._letters import Letters, check_message_id
from legion.services.post._mail_index import MailIndex
from legion.services.post._mailbox import Mailbox
from legion.services.post._manifest import BLOCK_BYTES, Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._part import Attachment, Part
from legion.services.post._planned_letter import PlannedLetter
from legion.services.post._reader import Reader
from legion.services.post._receipts import fingerprint
from legion.services.post._staged_pack import PackManifest, stage_pack
from legion.services.post._upload import Upload

_GONE = "This planned letter is gone. It was sent or deleted, or it belongs to another Guardian."
_UNREADABLE = "This planned letter cannot be read"


def _time(at: datetime) -> str:
    return f"{at:%a} {at.day} {at:%b %Y, %H:%M}"


class PlannedLetters:
    def __init__(
        self,
        files: PackFiles,
        index: MailIndex,
        letters: Letters,
        clock: Callable[[], float],
        notice: Callable[[Mailbox, Reader], bool],
        known: Callable[[Mailbox], bool],
        repository_root: Callable[[Path], Path],
    ) -> None:
        self._files = files
        self._index = index
        self._letters = letters
        self._clock = clock
        self._notice = notice
        self._known = known
        self._repository_root = repository_root
        self._reported: set[str] = set()

    @contextmanager
    def plan(self, writer: Reader, destination: Mailbox, at: datetime, manifest: Manifest, *, message_id: str | None = None) -> Iterator[Upload]:
        if message_id is not None:
            check_message_id(message_id)
        letter_id = uuid4().hex if message_id is None else fingerprint(writer.guardian, message_id)[:32]
        if destination.repository is not None:
            try:
                destination = destination.model_copy(update={"repository": self._repository_root(destination.repository)})
            except (OSError, ValueError):
                raise PostError("Post needs a repository") from None
        offset = at.utcoffset()
        if offset is None:
            raise PostError("Give the time as 2027-01-05T09:00. Add an offset such as +01:00 for another time zone.")
        at = at.replace(tzinfo=timezone(offset))
        item = PlannedLetter(
            letter_id=letter_id, at=at, writer=writer.guardian, session=writer.session, conversation=writer.conversation, destination=destination, text=manifest.text, parts=manifest.parts
        )
        prepared = PackManifest.prepare(item)
        if self._repeated(item, prepared):
            upload = Upload(None, prepared.manifest)
            yield upload
            upload.complete()
            upload.letter_id = letter_id
            return
        if self._index.delivered_plan(letter_id):
            raise PostError(_GONE, code="missing")
        if destination.guardian is None or not self._known(destination):
            raise PostError("Post needs a known destination")
        now = self._clock()
        if at.timestamp() <= now:
            local = datetime.fromtimestamp(now, UTC).astimezone()
            raise PostError(f"This time has passed. It is now {_time(local)}. Choose a later time.")
        if not manifest.text.strip():
            raise PostError("Write what the letter should say.")
        with stage_pack(self._files, prepared) as pack:
            try:
                yield pack.upload
                pack.upload.complete()
            except PostError as error:
                if error.code == "invalid" and (part := pack.upload.current_part) is not None:
                    raise PostError(f"Post could not read file {part.display_name}") from None
                raise
            try:
                self._files.publish(pack.folder, letter_id, write_through=True)
                pack.upload.accepted = True
            except OSError as error:
                if error.errno not in {errno.EEXIST, errno.ENOTEMPTY} or not self._repeated(item, prepared):
                    raise
            pack.upload.letter_id = letter_id

    def _repeated(self, item: PlannedLetter, prepared: PackManifest) -> bool:
        try:
            prior = self._stored(item.letter_id)
        except PostError as error:
            if error.code == "missing":
                return False
            raise
        if prior != prepared.manifest.model_copy(update={"session": prior.session, "conversation": prior.conversation}):
            raise PostError("This message ID already names a different letter", code="conflict")
        return True

    def list(self) -> dict[str, PlannedLetter | None]:
        rows: dict[str, PlannedLetter | None] = {}
        try:
            for letter_id in sorted(self._files.packs(self._files.root)):
                if not re.fullmatch(LETTER_ID, letter_id) or self._index.delivered_plan(letter_id):
                    continue
                try:
                    rows[letter_id] = self._stored(letter_id)
                except PostError as error:
                    if error.code != "missing":
                        rows[letter_id] = None
        except OSError as error:
            raise storage_error(error) from None
        return rows

    @overload
    def read(self, letter_id: str) -> PlannedLetter: ...

    @overload
    def read(self, letter_id: str, *, part_id: str) -> Attachment: ...

    def read(self, letter_id: str, *, part_id: str | None = None) -> PlannedLetter | Attachment:
        if not re.fullmatch(LETTER_ID, letter_id) or self._index.delivered_plan(letter_id):
            raise PostError(_GONE, code="missing")
        item = self._stored(letter_id)
        return item if part_id is None else self._files.attachment(letter_id, item, part_id)

    def _stored(self, letter_id: str) -> PlannedLetter:
        try:
            data = self._files.manifest_data(letter_id)
            item = PlannedLetter.model_validate_json(data)
            if item.letter_id != letter_id or item.destination.guardian is None:
                raise ValueError
        except (OSError, ValueError):
            if not (self._files.root / f"pack-{letter_id}").exists():
                raise PostError(_GONE, code="missing") from None
            raise PostError(f"{_UNREADABLE}. Delete it and plan it again.", code="unavailable") from None
        return item

    def delete(self, letter_id: str) -> None:
        if not re.fullmatch(LETTER_ID, letter_id) or self._index.delivered_plan(letter_id):
            raise PostError(_GONE, code="missing")
        try:
            self._files.retire(letter_id)
        except FileNotFoundError:
            raise PostError(_GONE, code="missing") from None
        except PermissionError:
            raise PostError("Try again.", code="unavailable") from None
        except OSError as error:
            raise storage_error(error) from None

    def send_due(self) -> None:
        now = self._clock()
        ids = self._files.packs(self._files.root)
        self._reported.intersection_update(ids)
        for letter_id in sorted(ids):
            if not re.fullmatch(LETTER_ID, letter_id):
                continue
            try:
                if not self._index.delivered_plan(letter_id):
                    try:
                        item = self._stored(letter_id)
                    except PostError as error:
                        if error.code != "missing" and letter_id not in self._reported:
                            logging.getLogger("legion.host").warning("%s: %s", _UNREADABLE, letter_id)
                            self._reported.add(letter_id)
                        continue
                    self._reported.discard(letter_id)
                    if item.at.timestamp() > now:
                        continue
                    self._send(item, now)
                self._files.retire(letter_id)
            except FileNotFoundError:
                continue
            except (OSError, PostError):
                logging.getLogger("legion.host").info("Planned letter %s will be tried again", letter_id)

    def _send(self, item: PlannedLetter, now: float) -> None:
        parts: dict[int, Part] = {}
        notes: list[str] = []
        for index, part in enumerate(item.parts):
            try:
                with self._files.open_part(item.letter_id, index, part).stream as stream:
                    for _ in part.checked_chunks(iter(lambda: stream.read(BLOCK_BYTES), b"")):
                        pass
            except (OSError, PostError):
                notes.append(f"The file {part.display_name} could not be read.")
            else:
                parts[index] = part
        if now > item.at.timestamp():
            names = "".join(f" · File: {part.display_name}" for part in parts.values())
            notes.append(f"Planned for {_time(item.at)}{names}")
        text = "\n\n".join([item.text, *notes])
        reader = Reader(item.writer, item.session, item.conversation)
        with self._letters.upload(reader, item.destination, item.letter_id, Manifest(text=text, parts=list(parts.values())), planned=True) as upload:
            for index, part in parts.items():
                with self._files.open_part(item.letter_id, index, part).stream as stream:
                    upload.start(part.part_id)
                    for data in iter(lambda: stream.read(BLOCK_BYTES), b""):
                        upload.write(data)
                    upload.end()
        if upload.accepted:
            try:
                self._notice(item.destination, reader)
            except (OSError, ValueError):
                logging.getLogger("legion.host").warning("Letter saved; wake failed.")
