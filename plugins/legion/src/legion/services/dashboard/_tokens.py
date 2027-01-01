import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from secrets import compare_digest
from time import time
from typing import Literal

from legion.core._bearer_keys import (
    KEY_LIFETIME,
    fingerprint,
    make_key,
    parse_fingerprint,
)
from legion.core._home import owner_path_safe
from legion.core._service_directory import ServiceDirectory

TokenRight = Literal["read", "read and answer"]
TokenState = Literal["waiting", "connected", "expired"]
_PREFIX = "lg-"
_FORMAT = 1
_SCHEMA = """CREATE TABLE tokens (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    right TEXT NOT NULL CHECK (right IN ('read', 'read and answer')),
    made REAL NOT NULL,
    fingerprint TEXT NOT NULL,
    last_used INTEGER
) STRICT"""


class TokenRejectedError(Exception):
    def __init__(self) -> None:
        super().__init__("This token does not work. Check it or make a new one in Legion.")


class StaleTokenError(Exception):
    def __init__(self) -> None:
        super().__init__("This token changed or was revoked. Reopen Authorization.")


class TokenStoreError(Exception):
    def __init__(self) -> None:
        super().__init__("Cannot read or save tokens. Check service folder permissions.")


@dataclass(frozen=True)
class TokenGrant:
    name: str
    right: TokenRight


@dataclass(frozen=True)
class TokenView:
    id: int
    name: str
    right: TokenRight
    made: float
    last_used: int | None
    state: TokenState
    revision: str = field(repr=False)


@dataclass(frozen=True)
class IssuedToken:
    id: int
    text: str = field(repr=False)
    revision: str = field(repr=False)


def _state(last_used: int | None, made: float, now: float) -> TokenState:
    if last_used is not None:
        return "connected"
    return "waiting" if now < made + KEY_LIFETIME else "expired"


class TokenStore:
    def __init__(self, home: Path, clock: Callable[[], float] = time) -> None:
        self._folder = ServiceDirectory(home)
        self._path = self._folder.path / "dashboard.sqlite"
        self._clock = clock

    @contextmanager
    def _transaction(self, *, write: bool = False, create: bool = False) -> Iterator[sqlite3.Connection | None]:
        try:
            for suffix in ("", "-journal", "-wal", "-shm"):
                if not owner_path_safe(self._path.with_name(self._path.name + suffix), self._folder.home):
                    raise TokenStoreError()
            if not create:
                try:
                    self._path.stat()
                except FileNotFoundError:
                    yield None
                    return
            if not self._folder.prepare_folder():
                raise TokenStoreError()
            if create:
                with suppress(FileExistsError):
                    self._path.touch(mode=0o600, exist_ok=False)
            if not os.access(self._path, os.R_OK | os.W_OK) or not os.access(self._folder.path, os.W_OK):
                raise TokenStoreError()
            with closing(sqlite3.connect(f"{self._path.as_uri()}?mode=rw", uri=True)) as db, db:
                db.row_factory = sqlite3.Row
                db.execute("BEGIN IMMEDIATE" if write or create else "BEGIN")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version != _FORMAT:
                    # SQLite can write a header before the first token is created.
                    if version != 0 or db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone() is not None:
                        raise TokenStoreError()
                    if not create:
                        yield None
                        return
                    db.execute(_SCHEMA)
                    db.execute(f"PRAGMA user_version = {_FORMAT}")
                yield db
        except (OSError, sqlite3.Error):
            raise TokenStoreError() from None

    def create(self, name: str, right: TokenRight) -> IssuedToken:
        text = make_key(_PREFIX)
        revision = fingerprint(text)
        with self._transaction(create=True) as db:
            assert db is not None
            cursor = db.execute(
                "INSERT INTO tokens (name, right, made, fingerprint) VALUES (?, ?, ?, ?)",
                (name, right, self._clock(), revision),
            )
            assert cursor.lastrowid is not None
            return IssuedToken(cursor.lastrowid, text, revision)

    def list(self) -> list[TokenView]:
        with self._transaction() as db:
            if db is None:
                return []
            now = self._clock()
            return [
                TokenView(row["id"], row["name"], row["right"], row["made"], row["last_used"], _state(row["last_used"], row["made"], now), row["fingerprint"])
                for row in db.execute("SELECT id, name, right, made, fingerprint, last_used FROM tokens ORDER BY id DESC")
            ]

    def check(self, text: str | None) -> TokenGrant:
        key_hash = parse_fingerprint(text or "", _PREFIX)
        if key_hash is None:
            raise TokenRejectedError()
        current = None
        with self._transaction() as db:
            if db is not None:
                for row in db.execute("SELECT id, name, right, made, fingerprint, last_used FROM tokens"):
                    if compare_digest(row["fingerprint"], key_hash):
                        current = row
        now = self._clock()
        if current is None or _state(current["last_used"], current["made"], now) == "expired":
            raise TokenRejectedError()
        if current["last_used"] == int(now // 60) * 60:
            return TokenGrant(current["name"], current["right"])

        with self._transaction(write=True) as db:
            if db is None:
                raise TokenRejectedError()
            # Another first use, change or revoke may have committed since the read.
            row = db.execute("SELECT name, right, made, fingerprint, last_used FROM tokens WHERE id = ?", (current["id"],)).fetchone()
            now = self._clock()
            if row is None or not compare_digest(row["fingerprint"], key_hash) or _state(row["last_used"], row["made"], now) == "expired":
                raise TokenRejectedError()
            minute = int(now // 60) * 60
            if row["last_used"] != minute:
                db.execute("UPDATE tokens SET last_used = ? WHERE id = ?", (minute, current["id"]))
            return TokenGrant(row["name"], row["right"])

    def change(self, view: TokenView) -> IssuedToken:
        text = make_key(_PREFIX)
        revision = fingerprint(text)
        with self._transaction(write=True) as db:
            if (
                db is None
                or not db.execute(
                    "UPDATE tokens SET made = ?, fingerprint = ?, last_used = NULL WHERE id = ? AND fingerprint = ? AND right = ?",
                    (self._clock(), revision, view.id, view.revision, view.right),
                ).rowcount
            ):
                raise StaleTokenError()
        return IssuedToken(view.id, text, revision)

    def revoke(self, view: TokenView) -> None:
        with self._transaction(write=True) as db:
            if db is None or not db.execute("DELETE FROM tokens WHERE id = ? AND fingerprint = ? AND right = ?", (view.id, view.revision, view.right)).rowcount:
                raise StaleTokenError()

    def set_right(self, view: TokenView, right: TokenRight) -> None:
        with self._transaction(write=True) as db:
            if (
                db is None
                or not db.execute(
                    "UPDATE tokens SET right = ? WHERE id = ? AND fingerprint = ? AND right = ?",
                    (right, view.id, view.revision, view.right),
                ).rowcount
            ):
                raise StaleTokenError()
