import logging
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from typing import Literal

from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, drop_orders
from legion.services.post._topic_catalog import TopicCatalog
from legion.services.post._topic_data import Channel


KEY_LIFETIME = 600
_KEY = re.compile(r"Bearer (ps-[A-Za-z0-9_-]{43})")
_LOG = logging.getLogger("legion.post")


@dataclass(frozen=True)
class ProgramGrant:
    channel: str
    fingerprint: str = field(repr=False)


@dataclass(frozen=True)
class IssuedKey:
    value: str = field(repr=False)
    issued: float  # Tells one key of a channel from another and is no secret.
    revoked: ProgramGrant | None = None


@dataclass(frozen=True)
class KeyStatus:
    state: Literal["connected", "waiting", "expired", "off"]
    issued: float | None = None


class ProgramKeys:
    def __init__(self, index: MailIndex, catalog: TopicCatalog, clock: Callable[[], float]) -> None:
        self.index = index
        self.catalog = catalog
        self.clock = clock

    def issue(self, channel: str, *, create: Channel | None = None) -> IssuedKey:
        key = "ps-" + token_urlsafe(32)
        fingerprint = sha256(key.encode("ascii")).hexdigest()
        with self.index.transaction() as db:
            if create is not None:
                self.catalog.validate_channel(create)
                if db.execute("SELECT 1 FROM channels WHERE id = ?", [channel]).fetchone():
                    raise PostError("Choose a new channel ID", code="conflict")
                db.execute("INSERT INTO channels(id, data) VALUES (?, ?)", [channel, create.model_dump_json()])
            config = self.catalog.channel(db, channel)
            if config is None or not config.own_program:
                raise PostError("Choose an own program channel", code="missing")
            previous = db.execute("SELECT json_extract(data, '$.program.fingerprint') FROM channels WHERE id = ?", [channel]).fetchone()[0]
            db.execute(
                """UPDATE channels SET data = json_set(data, '$.program', json_object('fingerprint', ?, 'issued', ?))
                   WHERE id = ?""",
                [fingerprint, self.clock(), channel],
            )
            drop_orders(db, channel)  # Somebody else may have sent them with the old key.
            # The saved number, which every later read gives: SQLite keeps fewer digits of it than Python.
            issued = db.execute("SELECT json_extract(data, '$.program.issued') FROM channels WHERE id = ?", [channel]).fetchone()[0]
        _LOG.info("Program key issued")
        return IssuedKey(key, issued, ProgramGrant(channel, previous) if previous else None)

    def authenticate(self, authorization: str) -> ProgramGrant:
        match = _KEY.fullmatch(authorization)
        if match is not None:
            fingerprint = sha256(match[1].encode("ascii")).hexdigest()
            with self.index.connection() as db:
                rows = db.execute(
                    """SELECT id, json_extract(data, '$.program.fingerprint') AS fingerprint,
                              json_extract(data, '$.program.connected') AS connected
                       FROM channels WHERE removed = 0 AND json_extract(data, '$.own_program') = 1
                       AND json_extract(data, '$.program') IS NOT NULL"""
                ).fetchall()
            current = None
            for row in rows:
                if compare_digest(row["fingerprint"], fingerprint):
                    current = row
            if current is not None:
                grant = ProgramGrant(current["id"], fingerprint)
                if current["connected"]:
                    return grant
                with self.index.transaction() as db:
                    self.check(db, grant)
                    row = db.execute(
                        """SELECT json_extract(data, '$.program.issued') AS issued,
                                  json_extract(data, '$.program.connected') AS connected FROM channels WHERE id = ?""",
                        [grant.channel],
                    ).fetchone()
                    if row["connected"]:
                        return grant
                    if row["issued"] + KEY_LIFETIME > self.clock():
                        db.execute("UPDATE channels SET data = json_set(data, '$.program.connected', 1) WHERE id = ?", [grant.channel])
                        _LOG.info("Program connected")
                        return grant
        raise PostError("Use the current program key", code="unauthorized")

    @staticmethod
    def check(db: sqlite3.Connection, grant: ProgramGrant) -> None:
        row = db.execute(
            """SELECT json_extract(data, '$.program.fingerprint') AS fingerprint FROM channels
               WHERE id = ? AND removed = 0 AND json_extract(data, '$.own_program') = 1""",
            [grant.channel],
        ).fetchone()
        if row is None or not compare_digest(row["fingerprint"] or "", grant.fingerprint):
            raise PostError("Use the current program key", code="unauthorized")

    def verify(self, grant: ProgramGrant) -> None:
        with self.index.connection() as db:
            self.check(db, grant)

    def status(self, channel: str) -> KeyStatus:
        with self.index.connection() as db:
            row = db.execute(
                """SELECT json_extract(data, '$.program.issued') AS issued,
                          json_extract(data, '$.program.connected') AS connected FROM channels WHERE id = ? AND removed = 0""",
                [channel],
            ).fetchone()
        issued = row["issued"] if row is not None else None
        if row is not None and row["connected"]:
            return KeyStatus("connected", issued)
        if issued is None:
            return KeyStatus("off")
        return KeyStatus("expired" if issued + KEY_LIFETIME <= self.clock() else "waiting", issued)
