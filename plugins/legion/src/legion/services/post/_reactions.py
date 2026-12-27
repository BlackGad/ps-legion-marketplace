import sqlite3
from collections.abc import Callable

from legion.services.post._entries import Entries, NewEntry
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, read_channel
from legion.services.post._saved_topic import Addresses, SavedTopic
from legion.services.post._topics import Topics


class Reactions:
    # The emojis that Guardians put on letters that came through a channel.

    def __init__(self, index: MailIndex, topics: Topics, clock: Callable[[], float], entries: Entries) -> None:
        self.index = index
        self.topics = topics
        self.clock = clock
        self.entries = entries

    def put(self, guardian: str, session: str, letter: sqlite3.Row, emoji: str) -> None:
        channel = letter["source_channel"]
        if channel is None:
            raise PostError("Only a letter from a channel can get an emoji.")
        addresses = self.topics.addresses(channel)
        with self.index.transaction() as db:
            config = read_channel(db, channel)
            if config is not None and "emojis" not in config.capabilities.outgoing:
                raise PostError("This channel has no emojis. Write a message instead.")
            target = self.topics.way_back(db, letter, guardian, addresses)
            if target is None:
                raise PostError("This letter has no way back through a topic.")
            at = self.clock()
            topic = target.topic.id or ""
            message = letter["reply_to"] or letter["message_id"]
            db.execute(
                """UPDATE entries SET settled = ?, superseded = 'replaced', outcome = 'failed'
                   WHERE channel = ? AND topic = ? AND kind = 'reaction' AND (guardian = ? OR guardian IS NULL)
                     AND COALESCE(provider_id, reacts_to) = ? AND settled IS NULL""",
                [at, channel, topic, guardian, message],
            )
            self._queue(db, letter, target, at, emoji, guardian=guardian, session=session)
        self.entries.signal(channel)

    def acknowledge(self, db: sqlite3.Connection, guardian: str, letter: sqlite3.Row, addresses: Addresses, at: float) -> bool:
        target = self.topics.way_back(db, letter, guardian, addresses)
        if target is None or "emojis" not in target.channel.capabilities.outgoing:
            return False
        message = letter["reply_to"] or letter["message_id"]
        if db.execute(
            """SELECT 1 FROM entries WHERE channel = ? AND topic = ? AND epoch = ? AND kind = 'reaction'
               AND COALESCE(provider_id, reacts_to) = ? AND (guardian = ? OR reacts_to = ?)""",
            [target.channel.id, target.topic.id or "", target.epoch, message, guardian, letter["message_id"]],
        ).fetchone():
            return False
        self._queue(db, letter, target, at, "👀")
        return True

    def _queue(self, db: sqlite3.Connection, letter: sqlite3.Row, target: SavedTopic, at: float, emoji: str, *, guardian: str | None = None, session: str | None = None) -> None:
        self.entries.insert(
            db,
            NewEntry(
                kind="reaction",
                channel=target.channel.id,
                topic=target.topic.id or "",
                guardian=guardian,
                session=session,
                epoch=target.epoch,
                emoji=emoji,
                reacts_to=letter["message_id"],
                provider_id=letter["reply_to"],
                at=at,
            ),
        )
