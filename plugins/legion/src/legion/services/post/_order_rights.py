import sqlite3
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._reader import Reader
from legion.services.post._topic_catalog import TopicCatalog
from legion.services.post._topic_data import OrderAnswer, Topic

_NOT_HELD = "This session does not hold this letter as unfinished work. Ask the owner before you act."
_NOT_AN_ORDER = "This letter is not an order. Ask the owner before you act."
_NOT_COVERED = "The topic does not allow this order for that repository. Ask the owner in a topic that does, or in this session."
_NO_REPOSITORY = "Post does not know this folder as a repository. Ask the owner before you act."


class OrderRights:
    # The right to give orders in a talk topic, and what an order under it covers.

    def __init__(self, index: MailIndex, catalog: TopicCatalog, clock: Callable[[], float]) -> None:
        self.index = index
        self.catalog = catalog
        self.clock = clock

    def allow(self, channel: str, topic: str | None, revision: str) -> None:
        # `revision` is the topic that the owner said yes to.
        with self.index.transaction() as db:
            item = self.catalog.topic(db, channel, topic)
            if item is None or item.revision != revision:
                raise PostError("Nothing was switched on. The topic is different now.", code="conflict")
            if item.topic.purpose != "talk" or not self.catalog.active(item):
                raise PostError("Only a talk topic that works can take orders")
            if item.orders_id is None:
                db.execute("UPDATE topics SET orders_id = ?, orders_at = ? WHERE channel = ? AND id = ?", [uuid4().hex, self.clock(), channel, topic or ""])

    def withdraw(self, channel: str, topic: str | None) -> None:
        with self.index.transaction() as db:
            db.execute("UPDATE topics SET orders_id = NULL WHERE channel = ? AND id = ? AND removed = 0", [channel, topic or ""])

    def check(self, reader: Reader, letter_id: str, repository: Path | None) -> OrderAnswer:
        # Whether the letter allows a protected action on `repository` right now. Nothing is kept.
        try:
            repository = self.catalog.repository(repository)
        except PostError:
            return OrderAnswer(allowed=False, answer=_NO_REPOSITORY)
        with self.index.connection() as db:
            row = self._order(db, letter_id)
        if row is None or (row["state"], row["taken_guardian"], row["taken_session"]) != ("taken", reader.guardian, reader.session):
            return OrderAnswer(allowed=False, answer=_NOT_HELD)
        if row["topic"] is None:
            return OrderAnswer(allowed=False, answer=_NOT_AN_ORDER)
        if not Topic.model_validate_json(row["topic"]).allows(reader.guardian, repository):
            return OrderAnswer(allowed=False, answer=_NOT_COVERED)
        return OrderAnswer(allowed=True)

    @staticmethod
    def _order(db: sqlite3.Connection, letter_id: str) -> sqlite3.Row | None:
        # The letter with the topic whose right it arrived under, while that right is alive.
        return db.execute(
            """SELECT letters.state, letters.taken_guardian, letters.taken_session, topics.data AS topic
               FROM letters LEFT JOIN topics ON topics.orders_id = letters.order_right WHERE letters.letter_id = ?""",
            [letter_id],
        ).fetchone()
