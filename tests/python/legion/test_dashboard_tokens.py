import sqlite3
import stat
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier, Event

import pytest

from legion.core._service_directory import ServiceDirectory
from legion.services.dashboard._tokens import (
    StaleTokenError,
    TokenGrant,
    TokenRejectedError,
    TokenStore,
    TokenStoreError,
)

REJECTED = "This token does not work. Check it or make a new one in Legion."
STALE = "This token changed or was revoked. Reopen Authorization."
UNAVAILABLE = "Cannot read or save tokens. Check service folder permissions."


@pytest.mark.parametrize(("age", "state"), [(599, "waiting"), (600, "expired")])
def test_first_use_deadline_and_restart(tmp_path: Path, age: int, state: str) -> None:
    now = 1000.0
    store = TokenStore(tmp_path, lambda: now)
    assert store.list() == []
    issued = store.create("Phone", "read")
    now += age
    assert store.list()[0].state == state
    if state == "expired":
        with pytest.raises(TokenRejectedError) as failure:
            store.check(issued.text)
        assert str(failure.value) == REJECTED
        return
    assert store.check(issued.text) == TokenGrant("Phone", "read")
    now += 621
    reopened = TokenStore(tmp_path, lambda: now)
    connected = reopened.list()[0]
    assert (connected.made, connected.last_used, connected.state) == (1000, 1560, "connected")
    assert reopened.check(issued.text) == TokenGrant("Phone", "read")
    assert reopened.list()[0].last_used == 2220


def test_two_first_uses_succeed(tmp_path: Path) -> None:
    store = TokenStore(tmp_path, lambda: 1000)
    issued = store.create("Tablet", "read and answer")
    ready = Barrier(2, timeout=120)

    def check() -> TokenGrant:
        after_read = True

        def clock() -> int:
            nonlocal after_read
            if after_read:
                after_read = False
                ready.wait()
            return 1599

        return TokenStore(tmp_path, clock).check(issued.text)

    with ThreadPoolExecutor(2) as pool:
        first, second = pool.submit(check), pool.submit(check)
        assert first.result() == second.result() == TokenGrant("Tablet", "read and answer")
    assert store.list()[0].state == "connected"


def test_checks_that_need_no_write_work_while_a_writer_is_active(tmp_path: Path) -> None:
    store = TokenStore(tmp_path, lambda: 1000)
    current = store.create("Tablet", "read")
    old = store.create("Phone", "read")
    store.revoke(next(view for view in store.list() if view.id == old.id))
    store.check(current.text)
    with closing(sqlite3.connect(ServiceDirectory(tmp_path).path / "dashboard.sqlite")) as other, ThreadPoolExecutor(4) as pool:
        other.execute("BEGIN IMMEDIATE")
        checks = [pool.submit(store.check, text) for text in (old.text, None, current.text, old.text)]
        assert checks[2].result(timeout=120) == TokenGrant("Tablet", "read")
        for check in (checks[0], checks[1], checks[3]):
            with pytest.raises(TokenRejectedError):
                check.result(timeout=120)


@pytest.mark.parametrize("action", ["change", "revoke"])
def test_change_before_recording_first_use_wins(tmp_path: Path, action: str) -> None:
    store = TokenStore(tmp_path, lambda: 1000)
    issued = store.create("Phone", "read")
    (view,) = store.list()
    read, record = Event(), Event()

    def clock() -> int:
        read.set()
        assert record.wait(120)
        return 1000

    with ThreadPoolExecutor(1) as pool:
        check = pool.submit(TokenStore(tmp_path, clock).check, issued.text)
        try:
            assert read.wait(120)
            getattr(store, action)(view)
        finally:
            record.set()
        with pytest.raises(TokenRejectedError):
            check.result(timeout=120)


@pytest.mark.parametrize("action", ["change", "revoke"])
def test_old_view_cannot_change_or_revoke(tmp_path: Path, action: str) -> None:
    now = 1000
    store = TokenStore(tmp_path, lambda: now)
    original = store.create("Tablet", "read and answer")
    old_view = store.list()[0]
    store.check(original.text)
    now += 600
    replacement = store.change(old_view)
    new_view = store.list()[0]
    assert (new_view.id, new_view.made, new_view.state, new_view.last_used) == (old_view.id, now, "waiting", None)
    assert new_view.revision == replacement.revision != old_view.revision
    with pytest.raises(TokenRejectedError) as rejected:
        store.check(original.text)
    assert str(rejected.value) == REJECTED
    with pytest.raises(StaleTokenError) as changed:
        getattr(store, action)(old_view)
    assert str(changed.value) == STALE
    assert store.check(replacement.text) == TokenGrant("Tablet", "read and answer")
    store.revoke(new_view)
    with pytest.raises(StaleTokenError) as revoked:
        getattr(store, action)(new_view)
    assert str(revoked.value) == STALE
    assert store.list() == []
    with pytest.raises(TokenRejectedError) as rejected:
        store.check(replacement.text)
    assert str(rejected.value) == REJECTED


@pytest.mark.parametrize("probe", ["list", "check"])
def test_first_creation_heals_empty_store(tmp_path: Path, probe: str) -> None:
    path = ServiceDirectory(tmp_path).path / "dashboard.sqlite"
    path.parent.mkdir(parents=True)
    path.touch(mode=0o600)
    store = TokenStore(tmp_path, lambda: 1000)
    if probe == "list":
        assert store.list() == []
    else:
        with pytest.raises(TokenRejectedError):
            store.check(None)
    issued = store.create("Phone", "read")
    assert store.check(issued.text) == TokenGrant("Phone", "read")


@pytest.mark.parametrize("problem", ["directory", "garbage", "format", "unversioned-table", "read-only"])
def test_store_failure(tmp_path: Path, problem: str) -> None:
    store = TokenStore(tmp_path, lambda: 1000)
    path = ServiceDirectory(tmp_path).path / "dashboard.sqlite"
    path.parent.mkdir(parents=True)
    text = "lg-" + "a" * 43
    if problem == "directory":
        path.mkdir()
    elif problem == "garbage":
        path.write_bytes(b"broken")
    elif problem == "format":
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA user_version = 99")
    elif problem == "unversioned-table":
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE other (id INTEGER PRIMARY KEY)")
        with pytest.raises(TokenStoreError):
            store.create("Phone", "read")
    else:
        text = store.create("Phone", "read").text
        path.chmod(stat.S_IREAD)
    try:
        with pytest.raises(TokenStoreError) as failure:
            store.check(text)
        assert str(failure.value) == UNAVAILABLE
    finally:
        if problem == "read-only":
            path.chmod(stat.S_IREAD | stat.S_IWRITE)


def test_credential_is_private(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    store = TokenStore(tmp_path, lambda: 1000)
    with caplog.at_level("DEBUG"):
        issued = store.create("Phone", "read")
        grant = store.check(issued.text)
        view = store.list()[0]
        for text in (None, "", issued.text + "\n", issued.text[:-1], "ps-" + issued.text[3:], "lg-" + "a" * 43):
            with pytest.raises(TokenRejectedError) as failure:
                store.check(text)
            assert str(failure.value) == REJECTED
            assert issued.text not in repr(failure.value)
    assert len(issued.text) == 46
    assert issued.text.startswith("lg-")
    assert issued.text not in repr((issued, grant, view))
    assert issued.text not in caplog.text
    for path in ServiceDirectory(tmp_path).path.iterdir():
        assert issued.text.encode() not in path.read_bytes()
