import logging
import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from hashlib import sha256
from secrets import compare_digest, token_urlsafe
from typing import Literal

from legion.services.post._channels import new_channel_id
from legion.services.post._error import PostError
from legion.services.post._mail_index import MailIndex, drop_orders, read_channel
from legion.services.post._topic_data import Capabilities, Channel, Mode

KEY_LIFETIME = 600
_KEY = re.compile(r"Bearer (ps-[A-Za-z0-9_-]{43})")
_LOG = logging.getLogger("legion.post")


@dataclass(frozen=True)
class ProgramGrant:
    channel: str
    fingerprint: str = field(repr=False)


@dataclass(frozen=True)
class IssuedKey:
    id: str
    value: str = field(repr=False)
    issued: float  # Tells one key of a channel from another and is no secret.
    revoked: ProgramGrant | None = None


@dataclass(frozen=True)
class KeyStatus:
    state: Literal["connected", "waiting", "expired", "off"]
    issued: float | None = None


class ProgramKeys:
    def __init__(self, index: MailIndex, clock: Callable[[], float]) -> None:
        self.index = index
        self.clock = clock

    def create(self, name: str, mode: Mode, capabilities: Capabilities, reserved: set[str]) -> IssuedKey:
        with self.index.transaction() as db:
            channel = new_channel_id(db, name, "program", reserved)
            config = Channel(id=channel, name=name, mode=mode, capabilities=capabilities, own_program=True)
            config.validate_configuration()
            db.execute("INSERT INTO channels(id, data) VALUES (?, ?)", [channel, config.model_dump_json()])
            issued = self._issue(db, channel)
        _LOG.info("Program key issued")
        return issued

    def issue(self, channel: str) -> IssuedKey:
        with self.index.transaction() as db:
            config = read_channel(db, channel)
            if config is None or not config.own_program:
                raise PostError("Choose an own program channel", code="missing")
            issued = self._issue(db, channel)
        _LOG.info("Program key issued")
        return issued

    def _issue(self, db: sqlite3.Connection, channel: str) -> IssuedKey:
        key = "ps-" + token_urlsafe(32)
        fingerprint = sha256(key.encode("ascii")).hexdigest()
        previous = db.execute("SELECT program_key_hash FROM channels WHERE id = ?", [channel]).fetchone()[0]
        issued = self.clock()
        db.execute(
            "UPDATE channels SET program_key_hash = ?, key_issued = ?, key_connected = 0 WHERE id = ?",
            [fingerprint, issued, channel],
        )
        drop_orders(db, channel)  # Somebody else may have sent them with the old key.
        return IssuedKey(channel, key, issued, ProgramGrant(channel, previous) if previous else None)

    def authenticate(self, authorization: str) -> ProgramGrant:
        match = _KEY.fullmatch(authorization)
        if match is not None:
            fingerprint = sha256(match[1].encode("ascii")).hexdigest()
            with self.index.connection() as db:
                rows = db.execute(
                    """SELECT id, program_key_hash, key_connected
                       FROM channels WHERE removed = 0 AND json_extract(data, '$.own_program') = 1
                       AND program_key_hash IS NOT NULL"""
                ).fetchall()
            current = None
            for row in rows:
                if compare_digest(row["program_key_hash"], fingerprint):
                    current = row
            if current is not None:
                grant = ProgramGrant(current["id"], fingerprint)
                if current["key_connected"]:
                    return grant
                with self.index.transaction() as db:
                    self.check(db, grant)
                    row = db.execute(
                        "SELECT key_issued, key_connected FROM channels WHERE id = ?",
                        [grant.channel],
                    ).fetchone()
                    if row["key_connected"]:
                        return grant
                    if row["key_issued"] + KEY_LIFETIME > self.clock():
                        db.execute("UPDATE channels SET key_connected = 1 WHERE id = ?", [grant.channel])
                        _LOG.info("Program connected")
                        return grant
        raise PostError("Use the current program key", code="unauthorized")

    @staticmethod
    def check(db: sqlite3.Connection, grant: ProgramGrant) -> None:
        row = db.execute(
            """SELECT program_key_hash FROM channels
               WHERE id = ? AND removed = 0 AND json_extract(data, '$.own_program') = 1""",
            [grant.channel],
        ).fetchone()
        if row is None or not compare_digest(row["program_key_hash"] or "", grant.fingerprint):
            raise PostError("Use the current program key", code="unauthorized")

    def verify(self, grant: ProgramGrant) -> None:
        with self.index.connection() as db:
            self.check(db, grant)

    def status(self, channel: str) -> KeyStatus:
        with self.index.connection() as db:
            row = db.execute(
                "SELECT key_issued, key_connected FROM channels WHERE id = ? AND removed = 0",
                [channel],
            ).fetchone()
        issued = row["key_issued"] if row is not None else None
        if row is not None and row["key_connected"]:
            return KeyStatus("connected", issued)
        if issued is None:
            return KeyStatus("off")
        return KeyStatus("expired" if issued + KEY_LIFETIME <= self.clock() else "waiting", issued)
