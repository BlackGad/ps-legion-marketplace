import sqlite3
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._topic_data import (
    Channel,
    Command,
    SavedTopic,
    Topic,
)


def queue_command(db: sqlite3.Connection, channel: str, command: Command, at: float) -> None:
    topic = command.topic or ""
    key = command.kind if command.topic is None else "topic"
    db.execute(
        "UPDATE entries SET settled = ?, failure = 'Replaced by a newer command' WHERE channel = ? AND topic = ? AND replace_key = ? AND settled IS NULL",
        [at, channel, topic, key],
    )
    db.execute(
        "INSERT INTO entries(id, channel, topic, command, replace_key, created, due) VALUES (?, ?, ?, ?, ?, ?, ?)",
        [uuid4().hex, channel, topic, command.model_dump_json(), key, at, at],
    )


class TopicCatalog:
    def __init__(self, index: MailIndex, clock: Callable[[], float], guardian_exists: Callable[[str], bool], repository_root: Callable[[Path], Path]) -> None:
        self.index = index
        self.clock = clock
        self.guardian_exists = guardian_exists
        self.repository_root = repository_root

    @staticmethod
    def channel(db: sqlite3.Connection, channel: str) -> Channel | None:
        row = db.execute("SELECT data FROM channels WHERE id = ? AND removed = 0", [channel]).fetchone()
        return Channel.model_validate_json(row["data"]) if row is not None else None

    def repository(self, path: Path | None) -> Path | None:
        if path is None:
            return None
        try:
            if path.is_absolute() and path.is_dir():
                return self.repository_root(path)
        except (OSError, RuntimeError, ValueError):
            pass
        raise PostError("Post needs a known repository")

    def save_channel(self, channel: Channel) -> None:
        caps = channel.capabilities
        if not caps.modes or not (caps.incoming or caps.outgoing):
            raise PostError("A channel needs a direction and mode")
        with self.index.transaction() as db:
            old = db.execute("SELECT * FROM channels WHERE id = ?", [channel.id]).fetchone()
            previous = self.channel(db, channel.id)
            if old is not None and previous is None:
                raise PostError("This channel ID has been removed", code="conflict")
            if (previous is None or previous.mode != channel.mode) and channel.mode not in caps.modes:
                raise PostError("The channel cannot use that mode")
            db.execute(
                "INSERT INTO channels(id, data) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET data = excluded.data",
                [channel.id, channel.model_dump_json()],
            )
            if previous is None or previous == channel:
                return
            at = self.clock()
            pairing_changed = previous.writer != channel.writer or previous.place != channel.place
            if pairing_changed or previous.capabilities != caps or previous.mode != channel.mode:
                db.execute("UPDATE topics SET revision = ? WHERE channel = ?", [uuid4().hex, channel.id])
            if pairing_changed:
                db.execute(
                    "UPDATE topics SET epoch = ?, changed_at = ?, last_session = NULL WHERE channel = ?",
                    [uuid4().hex, at, channel.id],
                )
            if previous.mode != channel.mode:
                if channel.mode == "simple":
                    db.execute("UPDATE topics SET removed = 1 WHERE channel = ? AND id != ''", [channel.id])
                if len(caps.modes) == 2:
                    queue_command(db, channel.id, Command(kind="mode_update", mode=channel.mode), at)

    def save_topic(self, channel: str, topic: Topic) -> None:
        if topic.id == "" or (topic.id is not None and (len(topic.id) > 128 or not topic.id.isprintable())):
            raise PostError("Post needs a valid topic ID")
        if topic.repositories:
            topic = topic.model_copy(update={"repositories": frozenset(self.repository(path) for path in topic.repositories)})
        self.validate_purpose(topic)
        with self.index.transaction() as db:
            config = self.channel(db, channel)
            if config is None or (topic.id is not None and config.mode != "topics"):
                raise PostError("Post needs a channel with this mode")
            if topic.purpose is not None and not self.supports(config, topic.purpose):
                raise PostError("The channel cannot carry this purpose")
            old = db.execute("SELECT * FROM topics WHERE channel = ? AND id = ?", [channel, topic.id or ""]).fetchone()
            previous = Topic.model_validate_json(old["data"]) if old is not None else None
            if old is not None and old["removed"]:
                raise PostError("This topic ID has been removed", code="conflict")
            if previous == topic:
                return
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
                db.execute("INSERT INTO text_ids VALUES (?)", [text_id])
            db.execute(
                """INSERT INTO topics(channel, id, data, revision, epoch, changed_at, text_id) VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(channel, id) DO UPDATE SET data = excluded.data, revision = excluded.revision,
                       epoch = excluded.epoch, changed_at = excluded.changed_at, text_id = excluded.text_id,
                       last_session = CASE WHEN topics.epoch = excluded.epoch THEN topics.last_session END""",
                [channel, topic.id or "", topic.model_dump_json(), revision, epoch, changed_at, text_id],
            )
            if topic.id is not None and (previous is None or previous.name != topic.name):
                kind = "topic_update" if old is not None and old["established"] else "topic_add"
                queue_command(db, channel, Command(kind=kind, topic=topic.id, name=topic.name), at)

    def remove_topic(self, channel: str, topic: str | None) -> None:
        with self.index.transaction() as db:
            removed = db.execute("UPDATE topics SET removed = 1 WHERE channel = ? AND id = ? AND removed = 0", [channel, topic or ""])
            if removed.rowcount and topic is not None:
                queue_command(db, channel, Command(kind="topic_delete", topic=topic), self.clock())

    def remove_channel(self, channel: str) -> None:
        with self.index.transaction() as db:
            db.execute("UPDATE channels SET removed = 1 WHERE id = ?", [channel])
            db.execute("UPDATE topics SET removed = 1 WHERE channel = ?", [channel])

    @staticmethod
    def supports(channel: Channel, purpose: str) -> bool:
        caps = channel.capabilities
        if channel.mode not in caps.modes:
            return False
        if purpose == "talk":
            return bool(caps.incoming and caps.outgoing)
        if purpose == "follow":
            return bool(caps.outgoing)
        return bool(caps.incoming)

    @staticmethod
    def validate_purpose(topic: Topic) -> None:
        guardians = topic.guardians
        repositories = topic.repositories
        if topic.purpose == "talk" and (guardians is None or len(guardians) > 1 or (repositories is not None and len(repositories) > 1) or topic.what_to_send or topic.what_comes_in):
            raise PostError("A talk topic needs one Guardian and any or one repository")
        if topic.purpose == "follow" and topic.what_comes_in:
            raise PostError("A follow topic cannot take messages in")
        if topic.purpose == "leave" and (guardians is not None or repositories is None or len(repositories) > 1 or topic.what_to_send):
            raise PostError("A repository topic needs one repository")

    def active(self, item: SavedTopic) -> bool:
        topic = item.topic
        return (
            topic.purpose is not None and self.supports(item.channel, topic.purpose) and (topic.guardians is None or bool(topic.guardians)) and (topic.repositories is None or bool(topic.repositories))
        )

    def refresh(self, db: sqlite3.Connection) -> None:
        for item in self.topics(db):
            topic = item.topic
            guardians = topic.guardians
            repositories = topic.repositories
            if guardians is not None:
                guardians = frozenset(guardian for guardian in guardians if self.guardian_exists(guardian))
            if repositories is not None:
                repositories = frozenset(path for path in repositories if path.is_dir())
            if guardians == topic.guardians and repositories == topic.repositories:
                continue
            current = topic.model_copy(update={"guardians": guardians, "repositories": repositories})
            revision = uuid4().hex
            db.execute(
                """UPDATE topics SET data = ?, revision = ?, epoch = ?, changed_at = ?, last_session = NULL
                   WHERE channel = ? AND id = ?""",
                [current.model_dump_json(), revision, revision, self.clock(), item.channel.id, topic.id or ""],
            )

    @staticmethod
    def topics(db: sqlite3.Connection, *, channel: str | None = None, topic: str | None = None) -> list[SavedTopic]:
        rows = db.execute(
            """SELECT topics.*, channels.data AS channel_data FROM topics JOIN channels ON channels.id = topics.channel
               WHERE topics.removed = 0 AND channels.removed = 0
               AND (? IS NULL OR (topics.channel = ? AND topics.id = ?)) ORDER BY topics.rowid""",
            [channel, channel, topic or ""],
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
            )
            for row in rows
        ]

    def topic(self, db: sqlite3.Connection, channel: str, topic: str | None) -> SavedTopic | None:
        return next(iter(self.topics(db, channel=channel, topic=topic)), None)
