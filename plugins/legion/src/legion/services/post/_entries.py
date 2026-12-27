import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from legion.services.post._topic_data import Command

type EntryKind = Literal["message", "reply", "test", "answer", "reaction", "command"]


@dataclass(frozen=True, kw_only=True)
class NewEntry:
    kind: EntryKind
    channel: str
    topic: str
    at: float
    pack: str | None = None
    guardian: str | None = None
    session: str | None = None
    repository: str | None = None
    purpose: str | None = None
    text_id: str | None = None
    message_id: str | None = None
    epoch: str | None = None
    needs_text: bool = False
    needs_files: bool = False
    command: Command | None = None
    emoji: str | None = None
    reacts_to: str | None = None
    provider_id: str | None = None


class Entries:
    def __init__(self, ready: Callable[[str], None]) -> None:
        self._ready = ready

    def signal(self, channel: str) -> None:
        try:
            self._ready(channel)
        except Exception:
            logging.getLogger("legion.post").warning("Post could not signal waiting entries")

    def insert(self, db: sqlite3.Connection, entry: NewEntry) -> str:
        entry_id = uuid4().hex
        db.execute(
            """INSERT INTO entries(id, kind, channel, topic, pack, guardian, session, repository, purpose,
                   text_id, message_id, epoch, needs_text, needs_files, command, emoji, reacts_to, provider_id, created, due)
               VALUES (:id, :kind, :channel, :topic, :pack, :guardian, :session, :repository, :purpose,
                   :text_id, :message_id, :epoch, :needs_text, :needs_files, :command, :emoji, :reacts_to, :provider_id, :at, :at)""",
            vars(entry) | {"id": entry_id, "command": entry.command.model_dump_json() if entry.command is not None else None},
        )
        return entry_id

    def queue_command(self, db: sqlite3.Connection, channel: str, command: Command, at: float, *, provider_id: str | None = None) -> str:
        # A newer command replaces a waiting one about the same topic, mode or menu.
        topic = command.topic or ""
        db.execute(
            """UPDATE entries SET settled = ?, superseded = 'replaced', outcome = 'failed'
               WHERE channel = ? AND topic = ? AND menu = ? AND kind = 'command' AND settled IS NULL""",
            [at, channel, topic, command.kind == "menu_update"],
        )
        return self.insert(db, NewEntry(kind="command", channel=channel, topic=topic, command=command, provider_id=provider_id, at=at))

    @staticmethod
    def fail(db: sqlite3.Connection, entry_id: str, now: float, code: str) -> None:
        # What the program already took may have arrived, so it is not called failed.
        db.execute(
            """UPDATE entries SET settled = ?, outcome = CASE WHEN handed THEN 'unconfirmed' ELSE 'failed' END,
                   result_data = NULL, failure_code = ? WHERE id = ? AND settled IS NULL""",
            [now, code, entry_id],
        )
