import sqlite3
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from legion.services.post._entries import Entries
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._topic_change import TopicChange
from legion.services.post._topic_data import (
    Addresses,
    Channel,
    Command,
    SavedTopic,
    Topic,
    TopicStatus,
)

_REMOVE_TOPICS = """UPDATE topics SET removed = 1, data = '', revision = '', epoch = '', changed_at = 0,
    text_id = NULL, provider_id = NULL, established = 0, last_session = NULL, orders_id = NULL WHERE channel = ?"""


@dataclass(frozen=True)
class TopicEdit:
    channel: Channel
    row: sqlite3.Row | None


class Topics:
    def __init__(
        self,
        index: MailIndex,
        clock: Callable[[], float],
        guardian_exists: Callable[[str], bool],
        repository_root: Callable[[Path], Path],
        channel: Callable[[sqlite3.Connection, str], Channel | None],
        entries: Entries,
    ) -> None:
        self.index = index
        self.clock = clock
        self.guardian_exists = guardian_exists
        self.repository_root = repository_root
        self.read_channel = channel
        self.entries = entries

    def saved_topics(self, channel: str) -> list[Topic]:
        with self.index.connection() as db:
            return [item.topic for item in self.list(db, channel=channel)]

    def topic_statuses(self, channel: str) -> list[TopicStatus]:
        addresses = self.addresses(channel)
        with self.index.connection() as db:
            waiting = {
                row["topic"] for row in db.execute("SELECT topic FROM entries WHERE channel = ? AND kind = 'command' AND json_extract(command, '$.topic') IS NOT NULL AND settled IS NULL", [channel])
            }
            statuses = []
            for item in self.list(db, channel=channel):
                reason = item.stopped_reason
                if reason is None and not item.usable(addresses):
                    reason = "The Guardian or repository is unavailable"
                command_waiting = (item.topic.id or "") in waiting
                orders = item.orders_id is not None
                allowed_at = item.orders_at if orders else None
                status = TopicStatus(**item.topic.model_dump(), stopped=reason is not None, reason=reason, command_waiting=command_waiting, orders=orders, orders_at=allowed_at, revision=item.revision)
                statuses.append(status)
            return statuses

    def repository(self, path: Path | None) -> Path | None:
        if path is None:
            return None
        try:
            if path.is_absolute() and path.is_dir():
                return self.repository_root(path)
        except (OSError, RuntimeError, ValueError):
            pass
        raise PostError("Post needs a known repository")

    def save_topic(self, channel: str, topic: Topic) -> None:
        if topic.repositories:
            topic = topic.model_copy(update={"repositories": frozenset(self.repository(path) for path in topic.repositories)})
        with self.index.transaction() as db:
            edit = self._topic_row(db, channel, topic.id)
            queued = self._write_topic(db, edit, topic)
        if queued:
            self.entries.signal(channel)

    def change_topic(self, channel: str, topic_id: str | None, change: TopicChange) -> None:
        # A named topic that does not exist yet is added when the change names it.
        pick = change.repositories
        if pick is not None and pick.action in {"only", "add"}:
            resolved = str(self.repository(Path(pick.value)))
            change = change.model_copy(update={"repositories": pick.model_copy(update={"value": resolved})})
        with self.index.transaction() as db:
            edit = self._topic_row(db, channel, topic_id)
            if edit.row is None and topic_id is not None and change.name is None:
                raise PostError("This topic was deleted.", code="missing")
            previous = Topic.model_validate_json(edit.row["data"]) if edit.row is not None else Topic(id=topic_id, name=edit.channel.name)
            queued = self._write_topic(db, edit, change.apply(previous))
        if queued:
            self.entries.signal(channel)

    def _topic_row(self, db: sqlite3.Connection, channel: str, topic: str | None) -> TopicEdit:
        if topic == "" or (topic is not None and (len(topic) > 128 or not topic.isprintable())):
            raise PostError("Post needs a valid topic ID")
        config = self.read_channel(db, channel)
        if config is None:
            raise PostError("This channel was deleted.", code="missing")
        if topic is not None and config.mode != "topics":
            raise PostError("Post needs a channel with this mode", code="missing")
        old = db.execute("SELECT * FROM topics WHERE channel = ? AND id = ?", [channel, topic or ""]).fetchone()
        if old is not None and old["removed"]:
            raise PostError("This topic was deleted.", code="missing")
        return TopicEdit(config, old)

    def _write_topic(self, db: sqlite3.Connection, edit: TopicEdit, topic: Topic) -> bool:
        # Return whether a command for the program now waits.
        topic.validate_purpose()
        config, old = edit.channel, edit.row
        previous = Topic.model_validate_json(old["data"]) if old is not None else None
        if previous == topic:
            return False
        # A purpose that the channel stopped carrying stays, so the owner can still change the rest.
        if topic.purpose is not None and (previous is None or previous.purpose != topic.purpose) and not config.supports(topic.purpose):
            raise PostError("The channel cannot carry this purpose")
        revision = uuid4().hex
        at = self.clock()
        epoch = revision
        changed_at = at
        text_id = None
        if previous is not None:
            assert old is not None
            if (previous.purpose, previous.guardians, previous.repositories) == (topic.purpose, topic.guardians, topic.repositories):
                epoch = old["epoch"]
                changed_at = old["changed_at"]
            if previous.what_to_send == topic.what_to_send:
                text_id = old["text_id"]
        if topic.what_to_send and text_id is None:
            text_id = uuid4().hex
        db.execute(
            """INSERT INTO topics(channel, id, data, revision, epoch, changed_at, text_id) VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(channel, id) DO UPDATE SET data = excluded.data, revision = excluded.revision,
                   epoch = excluded.epoch, changed_at = excluded.changed_at, text_id = excluded.text_id,
                   last_session = CASE WHEN topics.epoch = excluded.epoch THEN topics.last_session END,
                   orders_id = CASE WHEN topics.epoch = excluded.epoch THEN topics.orders_id END""",
            [config.id, topic.id or "", topic.model_dump_json(), revision, epoch, changed_at, text_id],
        )
        if topic.id is None or (previous is not None and previous.name == topic.name):
            return False
        kind = "topic_update" if old is not None and old["established"] else "topic_add"
        self.entries.queue_command(db, config.id, Command(kind=kind, topic=topic.id, name=topic.name), at, provider_id=old["provider_id"] if old is not None else None)
        return True

    def remove_topic(self, channel: str, topic: str) -> None:
        with self.index.transaction() as db:
            item = self.topic(db, channel, topic)
            if item is None:
                return
            self.entries.queue_command(db, channel, Command(kind="topic_delete", topic=topic), self.clock(), provider_id=item.provider_id)
            db.execute(f"{_REMOVE_TOPICS} AND id = ?", [channel, topic])
        self.entries.signal(channel)

    def way_back(self, db: sqlite3.Connection, letter: sqlite3.Row, guardian: str, addresses: Addresses) -> SavedTopic | None:
        # The talk topic that the letter came from, while it is unchanged and this Guardian's.
        if letter["source_channel"] is None:
            return None
        item = self.topic(db, letter["source_channel"], letter["source_topic"])
        if item is not None and item.topic.purpose == "talk" and item.epoch == letter["source_epoch"] and guardian in (item.topic.guardians or ()) and item.usable(addresses):
            return item
        return None

    def addresses(self, channel: str | None = None) -> Addresses:
        with self.index.connection() as db:
            topics = self.list(db, channel=channel)
        return self.addresses_of(topics)

    def addresses_of(self, topics: list[SavedTopic]) -> Addresses:
        # Which Guardians and folders that these topics name exist now.
        guardians: dict[str, bool | None] = {}
        repositories: set[Path] = set()
        for item in topics:
            for guardian in item.topic.guardians or ():
                if guardian not in guardians:
                    try:
                        guardians[guardian] = self.guardian_exists(guardian)
                    except (OSError, RuntimeError, ValueError):
                        guardians[guardian] = None
            for path in item.topic.repositories or ():
                with suppress(OSError, RuntimeError, ValueError):
                    if path.is_dir():
                        repositories.add(path)
        return Addresses(guardians, frozenset(repositories), frozenset(item.revision for item in topics))

    def refresh(self, db: sqlite3.Connection, addresses: Addresses, *, channel: str | None = None) -> list[SavedTopic]:
        topics = self.list(db, channel=channel)
        for index, item in enumerate(topics):
            topic = item.topic
            if topic.guardians is None or item.revision not in addresses.revisions:
                continue
            guardians = frozenset(name for name in topic.guardians if addresses.guardians.get(name) is not False)
            if guardians == topic.guardians:
                continue
            current = topic.model_copy(update={"guardians": guardians})
            revision = uuid4().hex
            at = self.clock()
            db.execute(
                """UPDATE topics SET data = ?, revision = ?, epoch = ?, changed_at = ?, last_session = NULL, orders_id = NULL
                   WHERE channel = ? AND id = ?""",
                [current.model_dump_json(), revision, revision, at, item.channel.id, topic.id or ""],
            )
            topics[index] = replace(item, topic=current, revision=revision, epoch=revision, changed_at=at, last_session=None, orders_id=None)
        return topics

    @staticmethod
    def list(db: sqlite3.Connection, *, channel: str | None = None, topic: str | None = None) -> list[SavedTopic]:
        rows = db.execute(
            """SELECT topics.*, channels.data AS channel_data FROM topics JOIN channels ON channels.id = topics.channel
               WHERE topics.removed = 0 AND channels.removed = 0
               AND (? IS NULL OR topics.channel = ?) AND (? IS NULL OR topics.id = ?) ORDER BY topics.rowid""",
            [channel, channel, topic, topic],
        )
        return [
            SavedTopic(
                Channel.model_validate_json(row["channel_data"]),
                Topic.model_validate_json(row["data"]),
                row["revision"],
                row["epoch"],
                row["changed_at"],
                row["text_id"],
                row["last_session"],
                bool(row["established"]),
                row["provider_id"],
                row["orders_id"],
                row["orders_at"],
            )
            for row in rows
        ]

    def topic(self, db: sqlite3.Connection, channel: str, topic: str | None) -> SavedTopic | None:
        return next(iter(self.list(db, channel=channel, topic=topic or "")), None)

    @staticmethod
    def remove_named(db: sqlite3.Connection, channel: str) -> None:
        db.execute(f"{_REMOVE_TOPICS} AND id != ''", [channel])
