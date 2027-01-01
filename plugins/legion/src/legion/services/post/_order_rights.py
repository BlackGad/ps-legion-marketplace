import sqlite3
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex
from legion.services.post._reader import Reader
from legion.services.post._topic_data import OrderAnswer, Topic, orders_count_note
from legion.services.post._topics import Topics

_NOT_HELD = "This session does not hold this letter as unfinished work. Ask the owner before you act."
_NOT_AN_ORDER = "This letter is not an order. Ask the owner before you act."
_NOT_COVERED = "The topic does not allow this order for that repository. Ask the owner in a topic that does, or in this session."
_NO_REPOSITORY = "Post does not know this folder. Ask the owner which repository to use."
_DASHBOARD_SCOPE = "This approves only the answer to its question, never deleting, spending, installing or giving access."


class OrderRights:
    # The right to give orders in a talk topic, and what an order under it covers.

    def __init__(self, index: MailIndex, topics: Topics, clock: Callable[[], float]) -> None:
        self.index = index
        self.topics = topics
        self.clock = clock

    def allow(self, channel: str, topic: str | None, revision: str) -> None:
        # `revision` is the topic that the owner said yes to.
        with self.index.transaction() as db:
            item = self.topics.topic(db, channel, topic)
            if item is None or item.revision != revision:
                raise PostError("Nothing was switched on. The topic is different now.", code="conflict")
            if item.topic.purpose != "talk" or not item.active:
                raise PostError("Only a talk topic that works can take orders")
            if item.orders_id is None:
                db.execute("UPDATE topics SET orders_id = ?, orders_at = ? WHERE channel = ? AND id = ?", [uuid4().hex, self.clock(), channel, topic or ""])

    def withdraw(self, channel: str, topic: str | None) -> None:
        with self.index.transaction() as db:
            db.execute("UPDATE topics SET orders_id = NULL WHERE channel = ? AND id = ? AND removed = 0", [channel, topic or ""])

    def check(self, reader: Reader, letter_id: str, repository: Path | None) -> OrderAnswer:
        # Whether the letter allows a protected action on `repository` right now. Nothing is kept.
        known_repository = True
        try:
            repository = self.topics.repository(repository)
        except PostError:
            known_repository = False
        with self.index.connection() as db:
            row = self._order(db, letter_id)
        held = row is not None and (row["state"], row["taken_guardian"], row["taken_session"]) == ("taken", reader.guardian, reader.session)
        if row is not None and row["source_guardian"] == "" and row["source_channel"] is None and row["authority"] == "order":
            return OrderAnswer(allowed=held, answer=_DASHBOARD_SCOPE if held else _NOT_HELD)
        if not known_repository:
            return OrderAnswer(allowed=False, answer=_NO_REPOSITORY)
        if row is None or not held:
            return OrderAnswer(allowed=False, answer=_NOT_HELD)
        if row["topic"] is None:
            return OrderAnswer(allowed=False, answer=self._not_an_order(row, reader, repository))
        if not Topic.model_validate_json(row["topic"]).allows(reader.guardian, repository):
            return OrderAnswer(allowed=False, answer=_NOT_COVERED)
        return OrderAnswer(allowed=True)

    @staticmethod
    def _not_an_order(row: sqlite3.Row, reader: Reader, repository: Path | None) -> str:
        # The owner can write their own word again where Orders is on by now. A topic that
        # changed or that this reader cannot use says nothing.
        if row["authority"] == "edited":
            return "The channel sent a newer version of this message. Post may not have kept it. Ask the owner if you are unsure what to do."
        if row["authority"] != "owner_word" or row["source_data"] is None or not Topic.model_validate_json(row["source_data"]).allows(reader.guardian, repository):
            return _NOT_AN_ORDER
        return f"{_NOT_AN_ORDER} Orders is on for its topic now, so ask the owner to write it again there. {orders_count_note(row['allowed_at'])}"

    @staticmethod
    def _order(db: sqlite3.Connection, letter_id: str) -> sqlite3.Row | None:
        # The letter with the topic whose right it arrived under, while that right is alive,
        # and the topic it came from, while that is unchanged and takes orders.
        return db.execute(
            """SELECT letters.state, letters.taken_guardian, letters.taken_session, letters.authority, letters.source AS source_guardian, letters.source_channel,
                      topics.data AS topic, source.data AS source_data, source.orders_at AS allowed_at
               FROM letters LEFT JOIN topics ON topics.orders_id = letters.order_right
               LEFT JOIN topics AS source ON source.channel = letters.source_channel AND source.id = COALESCE(letters.source_topic, '')
                   AND source.epoch = letters.source_epoch AND source.orders_id IS NOT NULL
               WHERE letters.letter_id = ?""",
            [letter_id],
        ).fetchone()
