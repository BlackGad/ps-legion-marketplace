import json
import logging
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path
from uuid import uuid4

from legion.core._home import same_path
from legion.services.post._channel_change import ChannelChange
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, drop_orders
from legion.services.post._topic_change import TopicChange
from legion.services.post._topic_data import (
    Channel,
    Capabilities,
    Binding,
    ChannelEnds,
    Command,
    Result,
    SavedTopic,
    Topic,
)

REPLACED = "Replaced by a newer one"
# The result of a message that the program took and never answered for: it may have arrived.
UNCONFIRMED = Result(status="unconfirmed").model_dump_json()
_REMOVE_TOPICS = """UPDATE topics SET removed = 1, data = '', revision = '', epoch = '', changed_at = 0,
    text_id = NULL, provider_id = NULL, established = 0, last_session = NULL, orders_id = NULL WHERE channel = ?"""


@dataclass(frozen=True)
class Addresses:
    guardians: dict[str, bool | None]
    repositories: frozenset[Path]
    revisions: frozenset[str]


def read_channel(data: str) -> Channel:
    fields = json.loads(data)
    fields.pop("program", None)
    return Channel.model_validate(fields)


def queue_command(db: sqlite3.Connection, channel: str, command: Command, at: float, *, provider_id: str | None = None) -> None:
    # A newer command replaces a waiting one about the same thing: a topic, the mode or the menu.
    topic = command.topic or ""
    db.execute(
        "UPDATE entries SET settled = ?, failure = ? WHERE channel = ? AND topic = ? AND menu = ? AND command IS NOT NULL AND settled IS NULL",
        [at, REPLACED, channel, topic, command.kind == "menu_update"],
    )
    db.execute(
        """INSERT INTO entries(id, channel, topic, command, provider_id, created, due)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        [uuid4().hex, channel, topic, command.model_dump_json(), provider_id, at, at],
    )


class TopicStatus(Topic):
    stopped: bool
    reason: str | None
    command_waiting: bool
    orders: bool = False  # The owner can give orders here.
    revision: str = ""  # Changes with anything that the owner is shown before allowing orders.


class TopicCatalog:
    def __init__(self, index: MailIndex, clock: Callable[[], float], guardian_exists: Callable[[str], bool], repository_root: Callable[[Path], Path], ready: Callable[[str], None]) -> None:
        self.index = index
        self.clock = clock
        self.guardian_exists = guardian_exists
        self.repository_root = repository_root
        self.ready = ready

    def signal(self, channel: str) -> None:
        try:
            self.ready(channel)
        except Exception:
            logging.getLogger("legion.post").warning("Post could not signal waiting entries")

    @staticmethod
    def channel(db: sqlite3.Connection, channel: str) -> Channel | None:
        row = db.execute("SELECT data FROM channels WHERE id = ? AND removed = 0", [channel]).fetchone()
        return read_channel(row["data"]) if row is not None else None

    def channel_list(self) -> list[Channel]:
        with self.index.connection() as db:
            return [read_channel(row["data"]) for row in db.execute("SELECT data FROM channels WHERE removed = 0 ORDER BY id")]

    def configuration(self, channel: str) -> Channel:
        with self.index.connection() as db:
            config = self.channel(db, channel)
        if config is None:
            raise PostError("Choose a channel", code="missing")
        return config

    def saved_topics(self, channel: str) -> list[Topic]:
        with self.index.connection() as db:
            return [item.topic for item in self.topics(db, channel=channel)]

    def topic_statuses(self, channel: str) -> list[TopicStatus]:
        addresses = self.addresses(channel)
        with self.index.connection() as db:
            waiting = {row["topic"] for row in db.execute("SELECT topic FROM entries WHERE channel = ? AND json_extract(command, '$.topic') IS NOT NULL AND settled IS NULL", [channel])}
            statuses = []
            for item in self.topics(db, channel=channel):
                reason = self.stopped_reason(item)
                if reason is None and not self.usable(item, addresses):
                    reason = "The Guardian or repository is unavailable"
                command_waiting = (item.topic.id or "") in waiting
                orders = item.orders_id is not None
                statuses.append(TopicStatus(**item.topic.model_dump(), stopped=reason is not None, reason=reason, command_waiting=command_waiting, orders=orders, revision=item.revision))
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

    @staticmethod
    def validate_channel(channel: Channel, *, check_mode: bool = True) -> None:
        if not channel.capabilities.modes or not (channel.capabilities.incoming or channel.capabilities.outgoing):
            raise PostError("A channel needs a direction and mode")
        if check_mode and channel.mode not in channel.capabilities.modes:
            raise PostError("The channel cannot use that mode")

    @staticmethod
    def _unused(db: sqlite3.Connection, channel: str) -> None:
        if db.execute("SELECT 1 FROM channels WHERE id = ?", [channel]).fetchone():
            raise PostError("Choose a new channel ID", code="conflict")

    def check_pairing(self, channel: str, kind: str, *, replace_key: bool) -> None:
        with self.index.connection() as db:
            if not replace_key:
                self._unused(db, channel)
                return
            previous = self.channel(db, channel)
            if previous is None or previous.binding is None or previous.binding.kind != kind:
                raise PostError("Choose a channel of this kind")

    def connect(self, channel: Channel, *, replace_key: bool) -> Binding | None:
        binding = channel.binding
        assert binding is not None
        with self.index.transaction() as db:
            previous = self.channel(db, channel.id)
            if replace_key:
                if previous is None or previous.binding is None or previous.binding.kind != binding.kind or previous.binding.account != binding.account:
                    raise PostError("Choose a key for the same account")
                channel = previous.model_copy(update={"binding": binding, "writer": channel.writer, "place": channel.place})
                drop_orders(db, channel.id)
            else:
                self._unused(db, channel.id)
            self.validate_channel(channel, check_mode=not replace_key)
            self._write_channel(db, previous, channel)
            if previous is None and len(channel.capabilities.modes) == 2:
                queue_command(db, channel.id, Command(kind="mode_update", mode=channel.mode), self.clock())
            return previous.binding if previous else None

    def update_capabilities(self, channel: str, capabilities: Capabilities) -> Channel:
        with self.index.transaction() as db:
            previous = self.channel(db, channel)
            if previous is None:
                raise PostError("Choose a channel", code="missing")
            if previous.capabilities == capabilities:
                return previous
            updated = previous.model_copy(update={"capabilities": capabilities})
            self._write_channel(db, previous, updated)
            return updated

    def save_channel(self, channel: Channel) -> None:
        with self.index.transaction() as db:
            old = db.execute("SELECT * FROM channels WHERE id = ?", [channel.id]).fetchone()
            previous = self.channel(db, channel.id)
            if old is not None and previous is None:
                raise PostError("This channel ID has been removed", code="conflict")
            self.validate_channel(channel, check_mode=channel.own_program or previous is None or previous.mode != channel.mode)
            queued = self._write_channel(db, previous, channel)
        if queued:
            self.signal(channel.id)

    def change_channel(self, channel: str, change: ChannelChange) -> None:
        with self.index.transaction() as db:
            previous = self.channel(db, channel)
            if previous is None:
                raise PostError("This channel was deleted.", code="missing")
            updated = change.apply(previous, self.clock())
            self.validate_channel(updated)
            ends = self.ends(previous, updated, [item.topic for item in self.topics(db, channel=channel)])
            self._agreed(ends.ids, change.ends)
            queued = self._write_channel(db, previous, updated)
        if queued:
            self.signal(channel)

    @staticmethod
    def _agreed(ends: frozenset[str | None], agreed: frozenset[str | None]) -> None:
        if not ends <= agreed:
            raise PostError("Nothing changed. Another window added to what this ends.", code="conflict")

    @classmethod
    def ends(cls, old: Channel, new: Channel, topics: Sequence[Topic]) -> ChannelEnds:
        deleted = [topic for topic in topics if topic.id is not None] if old.mode != "simple" and new.mode == "simple" else []
        stopped = [topic for topic in topics if (new.mode == "topics" or topic.id is None) and topic.purpose and cls.supports(old, topic.purpose) and not cls.supports(new, topic.purpose)]
        return ChannelEnds(deleted, stopped)

    def _write_channel(self, db: sqlite3.Connection, previous: Channel | None, channel: Channel) -> bool:
        # Return whether a command for the program now waits.
        db.execute(
            """INSERT INTO channels(id, data) VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET
               data = json_patch(excluded.data, json_object('program', json_extract(channels.data, '$.program')))""",
            [channel.id, channel.model_dump_json()],
        )
        if previous is None or previous == channel:
            return False
        if not self.supports(channel, "talk"):
            db.execute("UPDATE topics SET orders_id = NULL WHERE channel = ?", [channel.id])
        caps = channel.capabilities
        queued = False
        at = self.clock()
        pairing_changed = previous.writer != channel.writer or previous.place != channel.place
        if pairing_changed or previous.capabilities != caps or previous.mode != channel.mode or previous.name != channel.name:
            db.execute("UPDATE topics SET revision = ? WHERE channel = ? AND removed = 0", [uuid4().hex, channel.id])
        if pairing_changed:
            db.execute(
                "UPDATE topics SET epoch = ?, changed_at = ?, last_session = NULL, orders_id = NULL WHERE channel = ? AND removed = 0",
                [uuid4().hex, at, channel.id],
            )
            db.execute(
                """UPDATE entries SET settled = COALESCE(settled, ?), result = CASE WHEN handed THEN ? END, failure = 'The pairing changed'
                   WHERE channel = ? AND (settled IS NULL OR failure = ?) AND (command IS NULL OR ?)""",
                [at, UNCONFIRMED, channel.id, REPLACED, previous.place != channel.place],
            )
        if previous.mode != channel.mode:
            # The part outside the topics is a different place in another mode.
            db.execute("UPDATE topics SET orders_id = NULL WHERE channel = ? AND id = ''", [channel.id])
        if previous.mode != channel.mode and channel.mode == "simple":
            db.execute(f"{_REMOVE_TOPICS} AND id != ''", [channel.id])
            db.execute(
                """UPDATE entries SET settled = ?, failure = ?
                   WHERE channel = ? AND settled IS NULL AND json_extract(command, '$.kind') IN ('topic_add', 'topic_update')""",
                [at, REPLACED, channel.id],
            )
        if (previous.mode != channel.mode or previous.place != channel.place) and len(caps.modes) == 2:
            queue_command(db, channel.id, Command(kind="mode_update", mode=channel.mode), at)
            queued = True
        if previous.place != channel.place:
            db.execute("UPDATE topics SET provider_id = NULL, established = 0 WHERE channel = ?", [channel.id])
            db.execute("DELETE FROM message_ids WHERE channel = ?", [channel.id])
            if channel.mode == "topics":
                for item in self.topics(db, channel=channel.id):
                    if item.topic.id is not None:
                        queue_command(db, channel.id, Command(kind="topic_add", topic=item.topic.id, name=item.topic.name), at)
                        queued = True
        # A new place knows no menu yet. A menu that comes back may find an old list there, also when it is empty now.
        shown = [] if previous.place != channel.place else previous.shown_menu
        if channel.has_menu and (not previous.has_menu or channel.shown_menu != shown):
            queue_command(db, channel.id, Command(kind="menu_update", items=channel.shown_menu), at)
            queued = True
        return queued

    def save_topic(self, channel: str, topic: Topic) -> None:
        if topic.repositories:
            topic = topic.model_copy(update={"repositories": frozenset(self.repository(path) for path in topic.repositories)})
        with self.index.transaction() as db:
            config, old = self._topic_row(db, channel, topic.id)
            queued = self._write_topic(db, config, old, topic)
        if queued:
            self.signal(channel)

    def change_topic(self, channel: str, topic_id: str | None, change: TopicChange) -> None:
        # A named topic that does not exist yet is added when the change names it.
        pick = change.repositories
        if pick is not None and pick.action in {"only", "add"}:
            resolved = str(self.repository(Path(pick.value)))
            change = change.model_copy(update={"repositories": pick.model_copy(update={"value": resolved})})
        with self.index.transaction() as db:
            config, old = self._topic_row(db, channel, topic_id)
            if old is None and topic_id is not None and change.name is None:
                raise PostError("This topic was deleted.", code="missing")
            previous = Topic.model_validate_json(old["data"]) if old is not None else Topic(id=topic_id, name=config.name)
            queued = self._write_topic(db, config, old, change.apply(previous))
        if queued:
            self.signal(channel)

    def _topic_row(self, db: sqlite3.Connection, channel: str, topic: str | None) -> tuple[Channel, sqlite3.Row | None]:
        if topic == "" or (topic is not None and (len(topic) > 128 or not topic.isprintable())):
            raise PostError("Post needs a valid topic ID")
        config = self.channel(db, channel)
        if config is None:
            raise PostError("This channel was deleted.", code="missing")
        if topic is not None and config.mode != "topics":
            raise PostError("Post needs a channel with this mode", code="missing")
        old = db.execute("SELECT * FROM topics WHERE channel = ? AND id = ?", [channel, topic or ""]).fetchone()
        if old is not None and old["removed"]:
            raise PostError("This topic was deleted.", code="missing")
        return config, old

    def _write_topic(self, db: sqlite3.Connection, config: Channel, old: sqlite3.Row | None, topic: Topic) -> bool:
        # Return whether a command for the program now waits.
        self.validate_purpose(topic)
        previous = Topic.model_validate_json(old["data"]) if old is not None else None
        if previous == topic:
            return False
        # A purpose that the channel stopped carrying stays, so the owner can still change the rest.
        if topic.purpose is not None and (previous is None or previous.purpose != topic.purpose) and not self.supports(config, topic.purpose):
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
        queue_command(db, config.id, Command(kind=kind, topic=topic.id, name=topic.name), at, provider_id=old["provider_id"] if old is not None else None)
        return True

    def remove_topic(self, channel: str, topic: str) -> None:
        with self.index.transaction() as db:
            item = self.topic(db, channel, topic)
            if item is None:
                return
            queue_command(db, channel, Command(kind="topic_delete", topic=topic), self.clock(), provider_id=item.provider_id)
            db.execute(f"{_REMOVE_TOPICS} AND id = ?", [channel, topic])
        self.signal(channel)

    def remove_channel(self, channel: str, agreed: frozenset[str | None]) -> Binding | None:
        # `agreed` names the topics that the owner saw: nothing is removed when there are more now.
        with self.index.transaction() as db:
            used = frozenset(item.topic.id for item in self.topics(db, channel=channel) if item.topic.purpose or item.topic.id is not None)
            self._agreed(used, agreed)
            config = self.channel(db, channel)
            db.execute("UPDATE channels SET removed = 1, data = '', dropped = 0 WHERE id = ?", [channel])
            db.execute("UPDATE topics SET removed = 1, data = '', text_id = NULL, provider_id = NULL, last_session = NULL, orders_id = NULL WHERE channel = ? AND removed = 0", [channel])
        return config.binding if config else None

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

    def way_back(self, db: sqlite3.Connection, letter: sqlite3.Row, guardian: str, addresses: Addresses) -> SavedTopic | None:
        # The talk topic that the letter came from, while it is unchanged and this Guardian's.
        item = self.topic(db, letter["source_channel"], letter["source_topic"])
        if item is not None and item.topic.purpose == "talk" and item.epoch == letter["source_epoch"] and guardian in (item.topic.guardians or ()) and self.usable(item, addresses):
            return item
        return None

    def active(self, item: SavedTopic) -> bool:
        return self.stopped_reason(item) is None

    def stopped_reason(self, item: SavedTopic) -> str | None:
        topic = item.topic
        if topic.purpose is None:
            return "Nobody reads this topic"
        if not self.supports(item.channel, topic.purpose):
            return self._switch_on(item.channel, topic.purpose)
        if topic.guardians == frozenset():
            return "This topic needs a Guardian"
        if topic.repositories == frozenset():
            return "This topic needs a repository"
        return None

    @staticmethod
    def _switch_on(channel: Channel, purpose: str) -> str:
        # What the owner has to switch on for the channel to carry the purpose again.
        caps = channel.capabilities
        if channel.binding:
            return "Choose a supported mode" if channel.mode not in caps.modes else "The skill cannot carry this purpose"
        if channel.mode not in caps.modes:
            return f"Switch on the {channel.mode} mode"
        directions = []
        if purpose in {"talk", "leave"} and not caps.incoming:
            directions.append("To Legion")
        if purpose in {"talk", "follow"} and not caps.outgoing:
            directions.append("From Legion")
        return f"Switch on something under {' and '.join(directions)}"

    def addresses(self, channel: str | None = None) -> Addresses:
        with self.index.connection() as db:
            topics = self.topics(db, channel=channel)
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

    @staticmethod
    def usable(item: SavedTopic, addresses: Addresses, guardian: str | None = None, repository: Path | None = None) -> bool:
        topic = item.topic
        return (topic.guardians is None or any(addresses.guardians.get(name) and (guardian is None or name == guardian) for name in topic.guardians)) and (
            topic.repositories is None or any(path in addresses.repositories and (repository is None or same_path(path, repository)) for path in topic.repositories)
        )

    def refresh(self, db: sqlite3.Connection, addresses: Addresses, *, channel: str | None = None) -> list[SavedTopic]:
        topics = self.topics(db, channel=channel)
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
    def topics(db: sqlite3.Connection, *, channel: str | None = None, topic: str | None = None) -> list[SavedTopic]:
        rows = db.execute(
            """SELECT topics.*, channels.data AS channel_data FROM topics JOIN channels ON channels.id = topics.channel
               WHERE topics.removed = 0 AND channels.removed = 0
               AND (? IS NULL OR topics.channel = ?) AND (? IS NULL OR topics.id = ?) ORDER BY topics.rowid""",
            [channel, channel, topic, topic],
        )
        return [
            SavedTopic(
                read_channel(row["channel_data"]),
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
        return next(iter(self.topics(db, channel=channel, topic=topic or "")), None)
