import errno
import logging
import re
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import CancelledError
from contextlib import contextmanager, suppress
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
from legion.services.post._pack_files import PLANNED_FOLDER, PackFiles
from legion.services.post._part import Attachment, Part
from legion.services.post._planned_letter import PlannedLetter
from legion.services.post._reader import Reader
from legion.services.post._receipts import fingerprint
from legion.services.post._staged_pack import PackManifest, stage_pack
from legion.services.post._upload import Upload

_GONE = "This planned letter is gone. It was sent or deleted, or it belongs to another Guardian."
_UNREADABLE = "This planned letter cannot be read"
_UNAVAILABLE = "Planned letters are unavailable."
_TRY_AGAIN = "Try again."
_LOG = logging.getLogger("legion.host")


def _time(at: datetime) -> str:
    return f"{at:%a} {at.day} {at:%b %Y, %H:%M}"


def _blocks(files: PackFiles, letter_id: str, index: int, part: Part, stopping: Callable[[], bool]) -> Iterator[bytes]:
    if stopping():
        raise CancelledError
    try:
        with files.open_part(letter_id, index, part, preserve_io=True).stream as stream:
            while not stopping():
                block = stream.read(BLOCK_BYTES)
                if not block:
                    return
                yield block
            raise CancelledError
    except PermissionError as error:
        raise PostError(f"The file {part.display_name} is in use. {_TRY_AGAIN}", code="unavailable") from error


class PlannedLetters:
    def __init__(
        self,
        home: Path,
        index: MailIndex,
        letters: Letters,
        clock: Callable[[], float],
        notice: Callable[[Mailbox, Reader], bool],
        known: Callable[[Mailbox], bool],
        repository_root: Callable[[Path], Path],
    ) -> None:
        self._home = home
        self._packs: PackFiles | None = None
        self._index = index
        self._letters = letters
        self._clock = clock
        self._notice = notice
        self._known = known
        self._repository_root = repository_root
        self._waiting: dict[str, str] = {}
        self._storage_problem: str | None = None
        # Ordinary Post can still open if the planned store fails its checks.
        with suppress(PostError):
            self._storage()

    def _storage(self) -> PackFiles:
        try:
            if self._packs is None:
                files = PackFiles(self._home, PLANNED_FOLDER)
                files.recover()
                self._packs = files
            self._packs.check()
        except (OSError, PostError) as error:
            detail = error.strerror if isinstance(error, OSError) else str(error)
            raise PostError(self._storage_failed(detail or _TRY_AGAIN), code="unavailable") from None
        return self._packs

    def _storage_failed(self, detail: str) -> str:
        problem = f"{_UNAVAILABLE} {detail}"
        if problem != self._storage_problem:
            _LOG.warning("%s", problem)
            self._storage_problem = problem
        return problem

    @contextmanager
    def plan(self, writer: Reader, destination: Mailbox, at: datetime, manifest: Manifest, *, message_id: str | None = None) -> Iterator[Upload]:
        files = self._storage()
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
        if self._repeated(files, item, prepared):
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
        with stage_pack(files, prepared) as pack:
            try:
                yield pack.upload
                pack.upload.complete()
            except PostError as error:
                if error.code == "invalid" and (part := pack.upload.current_part) is not None:
                    raise PostError(f"Post could not read file {part.display_name}") from None
                raise
            try:
                files.publish(pack.folder, letter_id, write_through=True)
                pack.upload.accepted = True
            except OSError as error:
                if error.errno not in {errno.EEXIST, errno.ENOTEMPTY} or not self._repeated(files, item, prepared):
                    raise
            pack.upload.letter_id = letter_id

    def _repeated(self, files: PackFiles, item: PlannedLetter, prepared: PackManifest) -> bool:
        try:
            prior = self._stored(files, item.letter_id)
        except PostError as error:
            if error.code == "missing":
                return False
            raise
        if prior != prepared.manifest.model_copy(update={"session": prior.session, "conversation": prior.conversation}):
            raise PostError("This message ID already names a different letter", code="conflict")
        return True

    def list(self) -> dict[str, PlannedLetter | str | None]:
        rows: dict[str, PlannedLetter | str | None] = {}
        files = self._storage()
        delivered = self._index.delivered_plans()
        try:
            for letter_id in sorted(files.packs(files.root) - delivered):
                if not re.fullmatch(LETTER_ID, letter_id):
                    continue
                try:
                    item = self._stored(files, letter_id)
                except PostError as error:
                    if error.code != "missing":
                        rows[letter_id] = _TRY_AGAIN if str(error) == _TRY_AGAIN else None
                else:
                    rows[letter_id] = item.model_copy(update={"waiting_reason": self._waiting.get(letter_id)})
        except OSError as error:
            raise PostError(self._storage_failed(error.strerror or _TRY_AGAIN), code="unavailable") from None
        return rows

    @overload
    def read(self, letter_id: str) -> PlannedLetter: ...

    @overload
    def read(self, letter_id: str, *, part_id: str) -> Attachment: ...

    def read(self, letter_id: str, *, part_id: str | None = None) -> PlannedLetter | Attachment:
        if not re.fullmatch(LETTER_ID, letter_id) or self._index.delivered_plan(letter_id):
            raise PostError(_GONE, code="missing")
        files = self._storage()
        item = self._stored(files, letter_id)
        if part_id is None:
            return item
        try:
            return files.attachment(letter_id, item, part_id, preserve_io=True)
        except PermissionError:
            raise PostError(_TRY_AGAIN, code="unavailable") from None
        except OSError as error:
            raise storage_error(error) from None

    @staticmethod
    def _stored(files: PackFiles, letter_id: str) -> PlannedLetter:
        try:
            data = files.manifest_data(letter_id)
            item = PlannedLetter.model_validate_json(data)
            if item.letter_id != letter_id or item.destination.guardian is None:
                raise ValueError
        except PermissionError:
            raise PostError(_TRY_AGAIN, code="unavailable") from None
        except (FileNotFoundError, ValueError):
            if not (files.root / f"pack-{letter_id}").exists():
                raise PostError(_GONE, code="missing") from None
            raise PostError(f"{_UNREADABLE}. Delete it and plan it again.", code="unavailable") from None
        except OSError as error:
            raise storage_error(error) from None
        return item

    def delete(self, letter_id: str) -> None:
        if not re.fullmatch(LETTER_ID, letter_id) or self._index.delivered_plan(letter_id):
            raise PostError(_GONE, code="missing")
        try:
            self._storage().retire(letter_id)
        except FileNotFoundError:
            raise PostError(_GONE, code="missing") from None
        except PermissionError:
            raise PostError(_TRY_AGAIN, code="unavailable") from None
        except OSError as error:
            raise storage_error(error) from None

    def _wait(self, letter_id: str, reason: str) -> None:
        if self._waiting.get(letter_id) != reason:
            _LOG.warning("Planned letter %s is waiting", letter_id)
            self._waiting[letter_id] = reason

    def send_due(self, stopping: Callable[[], bool], cleanup_batch: int) -> None:
        if stopping():
            return
        try:
            files = self._storage()
            files.retry_released(cleanup_batch)
            ids = {letter_id for letter_id in files.packs(files.root) if re.fullmatch(LETTER_ID, letter_id)}
        except OSError as error:
            self._storage_failed(error.strerror or _TRY_AGAIN)
            return
        except PostError:
            return
        self._storage_problem = None
        self._waiting = {letter_id: reason for letter_id, reason in self._waiting.items() if letter_id in ids}
        due = self._due(files, ids, stopping)
        for item in sorted(due, key=lambda letter: (letter.at, letter.letter_id)):
            if stopping():
                return
            try:
                self._send(files, item, stopping)
                files.retire(item.letter_id)
                self._waiting.pop(item.letter_id, None)
            except CancelledError:
                return
            except FileNotFoundError:
                continue
            except (OSError, PostError) as error:
                self._wait(item.letter_id, str(error) if isinstance(error, PostError) else _TRY_AGAIN)

    def _due(self, files: PackFiles, ids: set[str], stopping: Callable[[], bool]) -> Sequence[PlannedLetter]:
        due: list[PlannedLetter] = []
        delivered = self._index.delivered_plans() if ids else set()
        now = self._clock()
        for letter_id in ids:
            if stopping():
                break
            try:
                if letter_id in delivered:
                    files.retire(letter_id)
                else:
                    item = self._stored(files, letter_id)
                    if item.at.timestamp() <= now:
                        due.append(item)
            except PostError as error:
                if error.code != "missing":
                    self._wait(letter_id, str(error))
            except FileNotFoundError:
                continue
            except OSError:
                self._wait(letter_id, _TRY_AGAIN)
        return due

    def _send(self, files: PackFiles, item: PlannedLetter, stopping: Callable[[], bool]) -> None:
        files.require_pack(item.letter_id)
        parts: dict[int, Part] = {}
        notes: list[str] = []
        for index, part in enumerate(item.parts):
            try:
                for _ in part.checked_chunks(_blocks(files, item.letter_id, index, part, stopping)):
                    pass
            except PostError as error:
                if isinstance(error.__cause__, PermissionError):
                    raise
                files.require_pack(item.letter_id)
                notes.append(f"The file {part.display_name} could not be read.")
            else:
                parts[index] = part
        if self._clock() - item.at.timestamp() > 60:
            names = "".join(f" · File: {part.display_name}" for part in parts.values())
            notes.append(f"Planned for {_time(item.at)}{names}")
        text = "\n\n".join([item.text, *notes])
        reader = Reader(item.writer, item.session, item.conversation)
        with self._letters.upload(reader, item.destination, item.letter_id, Manifest(text=text, parts=list(parts.values())), planned=True) as upload:
            for index, part in parts.items():
                upload.start(part.part_id)
                for data in _blocks(files, item.letter_id, index, part, stopping):
                    upload.write(data)
                upload.end()
            if stopping():
                raise CancelledError
            files.require_pack(item.letter_id)
        if upload.accepted:
            self._notice(item.destination, reader)
