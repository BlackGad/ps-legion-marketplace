import sqlite3
from collections.abc import Callable
from uuid import uuid4

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._topic_catalog import REPLACED, TopicCatalog


class Reactions:
    # The emojis that Guardians put on letters that came through a channel.

    def __init__(self, index: MailIndex, catalog: TopicCatalog, clock: Callable[[], float]) -> None:
        self.index = index
        self.catalog = catalog
        self.clock = clock

    def put(self, guardian: str, session: str, letter: sqlite3.Row, emoji: str) -> None:
        channel = letter["source_channel"]
        if channel is None:
            raise PostError("Only a letter from a channel can get an emoji.")
        addresses = self.catalog.addresses(channel)
        with self.index.transaction() as db:
            config = self.catalog.channel(db, channel)
            if config is not None and "emojis" not in config.capabilities.outgoing:
                raise PostError("This channel has no emojis. Write a message instead.")
            target = self.catalog.way_back(db, letter, guardian, addresses)
            if target is None:
                raise PostError("This letter has no way back through a topic.")
            at = self.clock()
            topic = target.topic.id or ""
            db.execute(
                """UPDATE entries SET settled = ?, failure = ?
                   WHERE channel = ? AND topic = ? AND guardian = ? AND reacts_to = ? AND settled IS NULL""",
                [at, REPLACED, channel, topic, guardian, letter["message_id"]],
            )
            db.execute(
                """INSERT INTO entries(id, channel, topic, guardian, session, purpose, way_back, epoch, needs_text, needs_files, emoji, reacts_to, created, due)
                   VALUES (?, ?, ?, ?, ?, 'talk', 1, ?, 0, 0, ?, ?, ?, ?)""",
                [uuid4().hex, channel, topic, guardian, session, target.epoch, emoji, letter["message_id"], at, at],
            )
        self.catalog.signal(channel)
