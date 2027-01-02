import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from legion.services.post._entries import Entries
from legion.services.post._entry_view import read_result
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, read_channel
from legion.services.post._manifest import METADATA_LIMIT, Manifest
from legion.services.post._pack_files import PackFiles
from legion.services.post._part import Attachment, Part
from legion.services.post._program_keys import ProgramGrant, ProgramKeys
from legion.services.post._queue import Queue
from legion.services.post._topic_data import (
    Command,
    Result,
)
from legion.services.post._topics import Topics

RETRY_SECONDS = 5


@dataclass(frozen=True)
class OutgoingPack:
    manifest: Manifest
    open_part: Callable[[int, Part], Attachment]


class Delivery:
    def __init__(self, index: MailIndex, files: PackFiles, topics: Topics, queue: Queue, clock: Callable[[], float], entries: Entries) -> None:
        self.index = index
        self.files = files
        self.topics = topics
        self.clock = clock
        self.entries = entries
        self.queue = queue

    def manifest(self, channel: str, entry_id: str) -> Manifest:
        manifest = self.pack(channel, entry_id).manifest
        self.hand_over(channel, entry_id)
        return manifest

    def pack(self, channel: str, entry_id: str, *, hand_over: bool = True) -> OutgoingPack:
        row = self._read_pack(channel, entry_id)
        pack_id = row["pack"]

        def open_part(index: int, part: Part) -> Attachment:
            attachment = self.files.open_part(pack_id, index, part)
            try:
                if hand_over:
                    self.hand_over(channel, entry_id)
            except PostError:
                attachment.stream.close()
                raise
            return attachment

        manifest = self.files.manifest(pack_id, row["digest"])
        if any("/" in part.display_name for part in manifest.parts):
            manifest = manifest.model_copy(
                update={
                    "parts": [part.model_copy(update={"display_name": part.file_name}) for part in manifest.parts],
                }
            )
        return OutgoingPack(manifest, open_part)

    def attachment(self, channel: str, entry_id: str, part_id: str) -> Attachment:
        pack = self.pack(channel, entry_id)
        for index, part in enumerate(pack.manifest.parts):
            if part.part_id == part_id:
                return pack.open_part(index, part)
        raise PostError("Choose a file offered to this channel", code="forbidden")

    def _read_pack(self, channel: str, entry_id: str) -> sqlite3.Row:
        if self.queue.entry(channel, entry_id) is not None:
            with self.index.connection() as db:
                row = db.execute(
                    """SELECT pack, digest FROM entries JOIN outgoing_packs ON entries.pack = outgoing_packs.id
                       WHERE channel = ? AND entries.id = ? AND settled IS NULL""",
                    [channel, entry_id],
                ).fetchone()
            if row is not None:
                return row
        raise PostError("Choose an entry offered to this channel", code="forbidden")

    def interrupted(self, channel: str) -> None:
        # After a service interruption a handed message may already be there.
        with self.index.transaction() as db:
            for row in db.execute("SELECT id FROM entries WHERE channel = ? AND handed AND settled IS NULL", [channel]):
                self.entries.fail(db, row["id"], self.clock(), "interrupted")

    def hand_over(self, channel: str, entry_id: str) -> None:
        # From here on the program has the text or a file, so the message may arrive.
        with self.index.transaction() as db:
            if not db.execute("UPDATE entries SET handed = 1 WHERE channel = ? AND id = ? AND settled IS NULL", [channel, entry_id]).rowcount:
                raise PostError("Choose an entry offered to this channel", code="forbidden")

    def record(self, channel: str, entry_id: str, result: Result, *, grant: ProgramGrant | None = None) -> None:
        with self.index.transaction() as db:
            if grant is not None:
                ProgramKeys.check(db, grant)
            row = db.execute("SELECT rowid, * FROM entries WHERE channel = ? AND id = ?", [channel, entry_id]).fetchone()
            config = read_channel(db, channel)
            if row is None or config is None:
                raise PostError("Choose an entry offered to this channel", code="forbidden" if grant else "missing")
            command = Command.model_validate_json(row["command"]) if row["kind"] == "command" else None
            added = command is not None and command.kind == "topic_add" and result.status == "done"
            if row["settled"] is not None and not (
                (added and row["superseded"] == "replaced")
                or (row["outcome"] == "failed" and row["result_data"] is None and result.status in {"arrived", "unconfirmed"})
                or (row["outcome"] == "unconfirmed" and result.status in {"arrived", "failed"})
            ):
                return
            at = self.clock()
            try:
                self._validate_result(row["kind"] not in {"command", "reaction"}, result, topic_added=added)
                if config.binding and (any(len(value) > 256 for value in result.message_ids) or len(result.topic_id or "") > 256 or len(result.model_dump_json().encode()) > METADATA_LIMIT):
                    raise PostError("Result is too large")
            except PostError:
                if not config.binding:
                    raise
                result = Result(status="failed" if row["kind"] in {"command", "reaction"} else "unconfirmed")
                added = False
            if result.status == "retry":
                if result == read_result(row) and at < row["due"]:
                    return
                due = at + RETRY_SECONDS if result.retry_at is None or result.retry_at <= at else result.retry_at
                db.execute(
                    """UPDATE entries SET due = ?, outcome = 'retry', result_data = ?, handed = CASE WHEN ? THEN 0 ELSE handed END WHERE id = ?""",
                    [due, result.model_dump_json(exclude={"status"}), bool(config.binding), entry_id],
                )
            else:
                if result.status in {"done", "arrived"}:
                    result = result.model_copy(update={"reason": None})
                # A late report updates delivery while the original stays marked as sent again.
                db.execute(
                    """UPDATE entries SET outcome = ?, result_data = ?, settled = ?, failure_code = NULL,
                           superseded = CASE WHEN superseded = 'resent' THEN superseded END WHERE id = ?""",
                    [result.status, result.model_dump_json(exclude={"status"}), at, entry_id],
                )
                if added:
                    topic = row["topic"]
                    established = bool(
                        db.execute(
                            "UPDATE topics SET provider_id = ?, established = 1 WHERE channel = ? AND id = ? AND removed = 0 AND established = 0",
                            [result.topic_id, channel, topic],
                        ).rowcount
                    )
                    if not established and result.topic_id is not None and row["provider_id"] is not None:
                        db.execute(
                            """UPDATE topics SET provider_id = ? WHERE channel = ? AND id = ? AND removed = 0 AND provider_id = ?
                               AND NOT EXISTS (SELECT 1 FROM entries WHERE channel = ? AND topic = ? AND kind = 'command' AND rowid > ?)""",
                            [result.topic_id, channel, topic, row["provider_id"], channel, topic, row["rowid"]],
                        )
                    if established:
                        db.execute(
                            """UPDATE entries SET command = json_set(command, '$.kind', 'topic_update'), provider_id = ?
                               WHERE channel = ? AND topic = ? AND settled IS NULL AND kind = 'command' AND json_extract(command, '$.kind') = 'topic_add'""",
                            [result.topic_id, channel, topic],
                        )
                    if result.topic_id is not None and "topics" in config.capabilities.modes and self.topics.topic(db, channel, topic) is None:
                        self.entries.queue_command(db, channel, Command(kind="topic_delete", topic=topic), at, provider_id=result.topic_id)
                db.executemany(
                    """INSERT INTO message_ids(channel, topic, id, entry) VALUES (?, ?, ?, ?)
                       ON CONFLICT DO UPDATE SET entry = excluded.entry
                       WHERE (SELECT rowid FROM entries WHERE id = excluded.entry) >=
                             (SELECT rowid FROM entries WHERE id = message_ids.entry)""",
                    ((channel, row["topic"], identifier, entry_id) for identifier in result.message_ids),
                )
        self.entries.signal(channel)

    @staticmethod
    def _validate_result(message: bool, result: Result, *, topic_added: bool) -> None:
        if (
            (message and result.status == "done")
            or (not message and (result.status in {"arrived", "unconfirmed"} or result.message_ids))
            or (result.status == "retry" and result.message_ids)
            or (result.topic_id is not None and not topic_added)
        ):
            raise PostError("Result does not fit this entry")
