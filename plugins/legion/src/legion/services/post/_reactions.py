import sqlite3
from collections.abc import Callable

from legion.services.post._entries import Entries, NewEntry
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._topic_catalog import TopicCatalog


class Reactions:
    # The emojis that Guardians put on letters that came through a channel.

    def __init__(self, index: MailIndex, catalog: TopicCatalog, clock: Callable[[], float], entries: Entries) -> None:
        self.index = index
        self.catalog = catalog
        self.clock = clock
        self.entries = entries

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
                """UPDATE entries SET settled = ?, superseded = 'replaced', outcome = CASE WHEN outcome = 'pending' THEN 'failed' ELSE outcome END
                   WHERE channel = ? AND topic = ? AND kind = 'reaction' AND guardian = ? AND reacts_to = ? AND settled IS NULL""",
                [at, channel, topic, guardian, letter["message_id"]],
            )
            self.entries.insert(
                db,
                NewEntry(kind="reaction", channel=channel, topic=topic, guardian=guardian, session=session, epoch=target.epoch, emoji=emoji, reacts_to=letter["message_id"], at=at),
            )
        self.catalog.signal(channel)
