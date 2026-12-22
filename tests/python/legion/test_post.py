import hashlib
import os
import shutil
import sqlite3
import sys
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier
from typing import BinaryIO, Literal
from uuid import uuid4

import pytest
from ps.di import DI
from pydantic import ValidationError

from legion.services.post import (
    Mailbox,
    MailStore,
    Manifest,
    Part,
    PartStream,
    Post,
    PostError,
    register_post,
)

if sys.platform == "win32":
    import _winapi


_DAY = 24 * 60 * 60
_MIB = 1024**2


class Clock:
    def __init__(self) -> None:
        self.now = 100

    def __call__(self) -> float:
        return self.now


def address(root: Path, repository: str = "repo", guardian: str = "recipient") -> Mailbox:
    return Mailbox(repository=root / repository, guardian=guardian)


def storage(root: Path) -> Path:
    return root / ".legion" / "service" / "post"


def manifest_with(data: bytes, part_id: str = "file") -> Manifest:
    return Manifest(text=f"See [attachment](cid:{part_id})", parts=[part(data, part_id)])


def part(data: bytes, part_id: str) -> Part:
    return Part(part_id=part_id, display_name=f"{part_id}.txt", size=len(data), digest=hashlib.sha256(data).hexdigest())


def test_offline_mailbox_uses_guardian_and_full_resolved_repository(tmp_path: Path) -> None:
    source = address(tmp_path, "a", "sender")
    destination = address(tmp_path, "b@repo/clone")
    destination.repository.mkdir(parents=True)
    alias = address(tmp_path, "alias")
    if sys.platform == "win32":
        _winapi.CreateJunction(str(destination.repository), str(alias.repository))
    else:
        alias.repository.symlink_to(destination.repository, target_is_directory=True)
    other_clone = address(tmp_path, "c/clone")
    other_guardian = address(tmp_path, "b@repo/clone", "someone")
    try:
        with MailStore(tmp_path, clock=Clock()) as post:
            letter = post.send(source, alias, "id", Manifest(text="Hello"), [])
            assert [item.letter_id for item in post.pending(destination)] == [letter]
            assert [item.letter_id for item in post.pending(alias)] == [letter]
            assert post.fetch(destination, letter).manifest.text == "Hello"
            for other in (other_clone, other_guardian):
                assert post.pending(other) == []
                with pytest.raises(PostError, match="not found"):
                    post.fetch(other, letter)
                with pytest.raises(PostError, match="not found"):
                    post.confirm_delivery(other, letter, "session")
                with pytest.raises(PostError, match="not found"):
                    post.confirm_handling(other, letter, "session")
                with pytest.raises(PostError, match="not found"):
                    post.send(other, source, "reply", Manifest(text="Reply"), [], reply_to=letter)
    finally:
        if sys.platform == "win32":
            alias.repository.rmdir()
        else:
            alias.repository.unlink()


def test_acceptance_is_complete_and_original_file_is_independent(tmp_path: Path) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    data = b"post-test-attachment\x00" * 8192
    original = tmp_path / "original"
    original.write_bytes(data)

    def chunks() -> Iterator[bytes]:
        with original.open("rb") as stream:
            while chunk := stream.read(8192):
                assert post.pending(destination) == []
                yield chunk

    with MailStore(tmp_path, clock=Clock()) as post:
        letter = post.send(source, destination, "id", manifest_with(data), [PartStream(part_id="file", chunks=chunks())])
        original.unlink()
        assert post.fetch(destination, letter).parts == {"file": data}
        with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as database:
            dump = "\n".join(database.iterdump())
        assert "post-test-attachment" not in dump
        assert "See [attachment]" not in dump
        assert "file.txt" not in dump
        assert "X'" not in dump
        assert b"post-test-attachment" not in (storage(tmp_path) / "index.sqlite3").read_bytes()


@pytest.mark.parametrize("text", ["[local](file:///local)", "[missing](cid:none)", "cid:none", 'href="FILE:///local"', "file:///C:/x", r"file:\\server\x"])
def test_rejects_links_outside_the_pack(text: str) -> None:
    with pytest.raises(ValidationError, match=r"web link|missing or invalid"):
        Manifest(text=text)


@pytest.mark.parametrize(
    "text",
    [
        "handlers[name](request)",
        "[x](#heading)",
        "[relative](../a)",
        '<img src="/a">',
        "[read][r]\n\n[r]:\r\n  https://example.org/notes",
        "Changed file: a.py",
        "```yaml\nfile: x\n```",
        "give file:line evidence",
        "every `cid:` names a part",
        "The part reference starts with cid:",
        "The part reference starts with cid:.",
    ],
)
def test_accepts_ordinary_text_without_parsing_link_markup(text: str) -> None:
    assert Manifest(text=text).text == text


def test_send_revalidates_mutated_manifest(tmp_path: Path) -> None:
    mailbox = address(tmp_path)
    manifest = manifest_with(b"abc")
    manifest.parts.append(manifest.parts[0])
    with MailStore(tmp_path, clock=Clock()) as post, pytest.raises(ValidationError, match="Duplicate part"):
        post.send(mailbox, mailbox, "id", manifest, [])


def test_rejects_unsafe_names_duplicate_manifest_ids_and_too_many_parts() -> None:
    valid = part(b"", "file")
    with pytest.raises(ValidationError, match="display name"):
        Part(part_id="file", display_name="../name", size=0, digest=valid.digest)
    with pytest.raises(ValidationError, match="Duplicate part"):
        Manifest(text="", parts=[valid, valid])
    with pytest.raises(ValidationError, match="at most 16"):
        Manifest(text="", parts=[part(b"", f"file-{index}") for index in range(17)])
    assert Manifest(text="Read [the docs](https://example.org/docs) or https://example.org.").parts == []


@pytest.mark.parametrize(
    ("streams", "reason"),
    [
        ([], "Missing part file"),
        ([PartStream(part_id="extra", chunks=[b""])], "Unexpected or duplicate part extra"),
        ([PartStream(part_id="file", chunks=[b"abc"]), PartStream(part_id="file", chunks=[b"abc"])], "Unexpected or duplicate part file"),
        ([PartStream(part_id="file", chunks=[b"ab"])], "does not match"),
        ([PartStream(part_id="file", chunks=[b"abd"])], "does not match"),
        ([PartStream(part_id="file", chunks=[b"abcd"])], "exceeds its declared size"),
    ],
)
def test_refuses_invalid_parts_without_publishing(tmp_path: Path, streams: list[PartStream], reason: str) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    with MailStore(tmp_path, clock=Clock()) as post:
        with pytest.raises(PostError, match=reason):
            post.send(source, destination, "id", manifest_with(b"abc"), streams)
        assert post.pending(destination) == []
        assert not list(storage(tmp_path).glob("*-*"))


def test_failed_input_stream_leaves_no_letter_and_can_retry(tmp_path: Path) -> None:
    def broken() -> Iterator[bytes]:
        yield b"a"
        raise OSError("private input detail")

    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    with MailStore(tmp_path, clock=Clock()) as post:
        manifest = manifest_with(b"abc")
        with pytest.raises(PostError, match=r"^Could not read part file$"):
            post.send(source, destination, "id", manifest, [PartStream(part_id="file", chunks=broken())])
        assert post.pending(destination) == []
        assert not list(storage(tmp_path).glob("stage-*"))
        with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as database:
            assert database.execute("SELECT letter_id FROM letters").fetchall() == []
        assert post.send(source, destination, "id", manifest, [PartStream(part_id="file", chunks=[b"abc"])])


def test_failed_manifest_write_cleans_partial_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mailbox = address(tmp_path)
    original = Path.open

    def fail_manifest_write(path: Path, mode: Literal["xb", "wb"]) -> BinaryIO:
        if path.name == "manifest.json" and mode == "xb":
            with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as database:
                identifier, state = database.execute("SELECT letter_id, state FROM letters").fetchone()
                assert state == "incoming"
                assert path.parent.name == f"stage-{identifier}"
            path.write_bytes(b"{")
            raise OSError
        return original(path, mode)

    with MailStore(tmp_path, clock=Clock()) as post:
        with monkeypatch.context() as fault:
            fault.setattr(Path, "open", fail_manifest_write)
            with pytest.raises(PostError, match="Could not stage"):
                post.send(mailbox, mailbox, "id", Manifest(text="Work"), [])
        assert not list(storage(tmp_path).glob("stage-*"))
        with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as database:
            assert database.execute("SELECT letter_id FROM letters").fetchall() == []
        assert post.send(mailbox, mailbox, "id", Manifest(text="Work"), [])


def test_repeat_uses_logical_content_and_source_address(tmp_path: Path) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    manifest = Manifest(text="See cid:a and cid:b.", parts=[part(b"a", "a"), part(b"b", "b")])

    def streams() -> list[PartStream]:
        return [PartStream(part_id="b", chunks=[b"b"]), PartStream(part_id="a", chunks=[b"", b"a"])]

    with MailStore(tmp_path, clock=Clock()) as post:
        original = post.send(source, destination, "id", manifest, streams())
        reordered = Manifest(text=manifest.text, parts=list(reversed(manifest.parts)))
        assert post.send(source, destination, "id", reordered, list(reversed(streams()))) == original
        assert post.send(source, destination, "id", manifest, [PartStream(part_id="b", chunks=[b"a"])]) == original
        with pytest.raises(PostError, match="different letter"):
            post.send(source, address(tmp_path, "elsewhere"), "id", manifest, streams())
        with pytest.raises(PostError, match="different letter"):
            post.send(source, destination, "id", Manifest(text="Changed", parts=manifest.parts), streams())
        with pytest.raises(PostError, match="different letter"):
            post.send(source, destination, "id", Manifest(text=manifest.text, parts=[part(b"c", "a"), part(b"b", "b")]), streams())
        with pytest.raises(PostError, match="different letter"):
            post.send(source, destination, "id", manifest, streams(), reply_to=original)
        assert post.send(address(tmp_path, "elsewhere", "sender"), destination, "id", manifest, streams()) != original
        assert len(post.pending(destination)) == 2


def test_concurrent_sends_share_one_receipt(tmp_path: Path) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    both_staged = Barrier(2, timeout=10)

    def chunks() -> Iterator[bytes]:
        both_staged.wait()
        yield b"abc"

    def send() -> str:
        return post.send(source, destination, "id", manifest_with(b"abc"), [PartStream(part_id="file", chunks=chunks())])

    with MailStore(tmp_path, clock=Clock()) as post, ThreadPoolExecutor(2) as pool:
        sent = list(pool.map(lambda _: send(), range(2)))
        assert sent[0] == sent[1]
        assert [item.letter_id for item in post.pending(destination)] == sent[:1]
        assert len(list(storage(tmp_path).glob("pack-*"))) == 1
        assert not list(storage(tmp_path).glob("stage-*"))


def test_incoming_is_hidden_and_only_gets_its_cursor_at_acceptance(tmp_path: Path) -> None:
    mailbox = address(tmp_path)
    root = storage(tmp_path)
    clock = Clock()
    with MailStore(tmp_path, clock=clock) as post:

        def chunks() -> Iterator[bytes]:
            with closing(sqlite3.connect(root / "index.sqlite3")) as database:
                incoming, state = database.execute("SELECT letter_id, state FROM letters").fetchone()
                assert state == "incoming"
            assert (root / f"stage-{incoming}").is_dir()
            assert post.pending(mailbox) == []
            with pytest.raises(PostError, match="not found"):
                post.fetch(mailbox, incoming)
            with pytest.raises(PostError, match="not found"):
                post.confirm_delivery(mailbox, incoming, "reader")
            other = post.send(mailbox, mailbox, "other", Manifest(text="Quick"), [])
            (first,) = post.pending(mailbox)
            assert first.letter_id == other
            clock.now += 1
            yield b"abc"
            assert post.pending(mailbox, after=first.sequence) == []

        letter = post.send(mailbox, mailbox, "slow", manifest_with(b"abc"), [PartStream(part_id="file", chunks=chunks())])
        first, second = post.pending(mailbox)
        assert second.saved_at == clock.now
        assert [item.letter_id for item in post.pending(mailbox, after=first.sequence)] == [letter]


def test_concurrent_readers_record_delivery_and_settlement_once(tmp_path: Path) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    both_fetched = Barrier(2, timeout=10)
    both_delivered = Barrier(2, timeout=10)

    def read(session: str) -> str | None:
        assert post.fetch(destination, letter).manifest.text == "Work"
        both_fetched.wait()
        post.confirm_delivery(destination, letter, session)
        both_delivered.wait()
        return post.confirm_handling(destination, letter, session).handled_by

    with MailStore(tmp_path, clock=Clock()) as post, ThreadPoolExecutor(2) as pool:
        letter = post.send(source, destination, "id", Manifest(text="Work"), [])
        with pytest.raises(PostError, match="Confirm delivery"):
            post.confirm_handling(destination, letter, "reader")
        results = list(pool.map(read, ["first", "second"]))
        assert results[0] == results[1]
        assert results[0] in {"first", "second"}
        assert post.pending(destination) == []
        saved = post.fetch(destination, letter).envelope
        assert saved.delivered_by in {"first", "second"}
        assert post.confirm_delivery(destination, letter, "third") == saved
        assert post.confirm_handling(destination, letter, "third") == saved


def test_paging_unfinished_delivery_and_seven_day_retention(tmp_path: Path) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    clock = Clock()
    manifest = Manifest(text="Work")
    with MailStore(tmp_path, clock=clock) as post:
        first = post.send(source, destination, "id-1", manifest, [])
        second = post.send(source, destination, "id-2", manifest, [])
        third = post.send(source, destination, "id-3", manifest, [])
        page = post.pending(destination, limit=1)
        clock.now += 2
        post.confirm_delivery(destination, first, "delivery")
        clock.now += 3
        settled = post.confirm_handling(destination, first, "settlement")
        assert settled.delivered_at == 102
        assert settled.handled_at == 105
        post.confirm_delivery(destination, second, "left-session")
        assert [item.letter_id for item in post.pending(destination, after=page[0].sequence)] == [second, third]
        clock.now += 7 * _DAY - 1
        assert post.send(source, destination, "id-1", manifest, []) == first
    clock.now += 1
    with MailStore(tmp_path, clock=clock) as post:
        unfinished, saved = post.pending(destination)
        assert unfinished.letter_id == second
        assert unfinished.delivered_by == "left-session"
        assert saved.letter_id == third
        assert saved.delivered_by is None
        assert not (storage(tmp_path) / f"pack-{first}").exists()
        assert post.confirm_handling(destination, second, "new-session").handled_by == "new-session"
        assert post.send(source, destination, "id-1", manifest, []) != first


@pytest.mark.parametrize("first_operation", ["fetch", "reply", "retry", "changed retry"])
def test_retention_applies_beyond_one_cleanup_batch(tmp_path: Path, first_operation: str) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    clock = Clock()
    manifest = Manifest(text="Work")
    with MailStore(tmp_path, clock=clock) as post:
        settled = []
        for number in range(65):
            letter = post.send(source, destination, str(number), manifest, [])
            post.confirm_delivery(destination, letter, "reader")
            post.confirm_handling(destination, letter, "reader")
            settled.append(letter)
            clock.now += 1
        letter = settled[-1]
        clock.now += 7 * _DAY - 1
        if first_operation == "fetch":
            with pytest.raises(PostError, match="not found"):
                post.fetch(destination, letter)
            assert list(storage(tmp_path).glob("pack-*")) == [storage(tmp_path) / f"pack-{letter}"]
        elif first_operation == "reply":
            with pytest.raises(PostError, match="not found"):
                post.send(destination, source, "reply", manifest, [], reply_to=letter)
        else:
            retry = manifest if first_operation == "retry" else Manifest(text="Changed")
            replacement = post.send(source, destination, "64", retry, [])
            assert replacement != letter
            assert not (storage(tmp_path) / f"pack-{letter}").exists()
            assert [item.letter_id for item in post.pending(destination)] == [replacement]


def test_pack_and_in_flight_byte_quotas(tmp_path: Path) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    clock = Clock()
    max_part = Part(part_id="file", display_name="file", size=64 * _MIB, digest="0" * 64)
    manifest = Manifest(text="", parts=[max_part])
    reserved = Manifest(text="", parts=[max_part.model_copy(update={"size": 63 * _MIB})])

    def attempt(source: Mailbox, count: int, *, different_sources: bool) -> None:
        next_source = address(tmp_path, f"source-{count}", "sender") if different_sources else source

        def stage_next() -> Iterator[bytes]:
            attempt(next_source, count - 1, different_sources=different_sources)
            yield b""

        if count:
            with pytest.raises(PostError, match="does not match"):
                post.send(source, destination, str(count), reserved, [PartStream(part_id="file", chunks=stage_next())])
        else:
            limit = "home" if different_sources else "source"
            with pytest.raises(PostError, match=f"{limit} capacity"):
                post.send(source, destination, "over-limit", reserved, [])

    with MailStore(tmp_path, clock=clock) as post:
        with pytest.raises(PostError, match="64 MiB"):
            post.send(source, destination, "id", manifest, [])
        attempt(source, 4, different_sources=False)
        attempt(source, 16, different_sources=True)
        assert post.send(source, destination, "released", Manifest(text="Hello"), [])


@pytest.mark.parametrize(("count", "size", "limit"), [(1000, 100, "source"), (4, 64 * _MIB, "source"), (10000, 100, "home"), (20, 52 * _MIB, "home")])
def test_indexed_mail_capacity_counts_pending_letters(tmp_path: Path, count: int, size: int, limit: str) -> None:
    source, destination = address(tmp_path, guardian="sender"), address(tmp_path)
    clock = Clock()
    with MailStore(tmp_path, clock=clock):
        pass
    with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as database, database:
        database.executemany(
            """INSERT INTO letters (letter_id, source, destination, message_id, state, saved_at, manifest_digest, size, part_count)
               VALUES (?, ?, ?, ?, 'pending', 100, 'digest', ?, 0)""",
            ([f"{index:032x}", source.key if limit == "source" else f"sender@source-{index}", destination.key, str(index), size] for index in range(count)),
        )
    with MailStore(tmp_path, clock=clock) as post, pytest.raises(PostError, match=f"{limit} capacity"):
        post.send(source, destination, "too-many", Manifest(text="Overflow"), [])


@pytest.mark.parametrize("phase", ["staging", "published", "published-with-extra", "accepted"])
def test_recovery_uses_incoming_rows(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str) -> None:
    home, restart = tmp_path / "original", tmp_path / "restart"
    mailbox = address(tmp_path)
    root, snapshot = storage(home), storage(restart)
    clock = Clock()
    data = b"abc"

    def send(post: Post) -> str:
        return post.send(mailbox, mailbox, "id", manifest_with(data), [PartStream(part_id="file", chunks=[data])])

    def capture(folder: Path) -> None:
        # Take a crash image while SQLite is between transactions.
        snapshot.mkdir(parents=True, mode=0o700)
        shutil.copy2(root / "index.sqlite3", snapshot / "index.sqlite3")
        shutil.copytree(folder, snapshot / folder.name)

    rename = Path.rename

    def capture_publication(path: Path, target: Path) -> Path:
        published = rename(path, target)
        capture(published)
        return published

    def chunks() -> Iterator[bytes]:
        capture(next(root.glob("stage-*")))
        yield data

    with MailStore(home, clock=clock) as post:
        if phase == "staging":
            original = post.send(mailbox, mailbox, "id", manifest_with(data), [PartStream(part_id="file", chunks=chunks())])
        elif phase in {"published", "published-with-extra"}:
            with monkeypatch.context() as fault:
                fault.setattr(Path, "rename", capture_publication)
                original = send(post)
        else:
            original = send(post)
            capture(root / f"pack-{original}")

    owned = next(snapshot.glob("*-*"))
    if phase == "staging":
        (owned / "manifest.json").write_bytes(b"{")
    extra = owned / "part-15"
    if phase == "published-with-extra":
        extra.write_bytes(b"unrelated")
    unknown = []
    for prefix in ("stage", "pack"):
        identifier = uuid4().hex
        folder = snapshot / f"{prefix}-{identifier}"
        shutil.copytree(root / f"pack-{original}", folder)
        (folder / ".post-pack").write_text(identifier, encoding="ascii")
        unknown.append(folder)
    with MailStore(restart, clock=clock) as reopened:
        assert all({entry.name for entry in folder.iterdir()} == {".post-pack", "manifest.json", "part-00"} for folder in unknown)
        if phase == "accepted":
            assert owned.is_dir()
            assert send(reopened) == original
            assert reopened.fetch(mailbox, original).parts == {"file": data}
        else:
            assert reopened.pending(mailbox) == []
            if phase == "published-with-extra":
                assert {entry.name for entry in owned.iterdir()} == {"manifest.json", "part-00", "part-15"}
                assert extra.read_bytes() == b"unrelated"
            else:
                assert not owned.exists()
            with closing(sqlite3.connect(snapshot / "index.sqlite3")) as database:
                assert database.execute("SELECT letter_id FROM letters").fetchall() == []
            assert send(reopened) != original


def test_expiry_preserves_pack_with_unexpected_file(tmp_path: Path) -> None:
    mailbox = address(tmp_path)
    clock = Clock()
    with MailStore(tmp_path, clock=clock) as post:
        letter = post.send(mailbox, mailbox, "id", manifest_with(b"abc"), [PartStream(part_id="file", chunks=[b"abc"])])
        post.confirm_delivery(mailbox, letter, "reader")
        post.confirm_handling(mailbox, letter, "reader")
        pack = storage(tmp_path) / f"pack-{letter}"
        extra = pack / "part-15"
        extra.write_bytes(b"unrelated")
        clock.now += 7 * _DAY
        with pytest.raises(PostError, match="not found"):
            post.fetch(mailbox, letter)
        assert {entry.name for entry in pack.iterdir()} == {"manifest.json", "part-00", "part-15"}
        assert extra.read_bytes() == b"unrelated"


@pytest.mark.parametrize("cleanup", ["expiry", "startup expiry", "failed upload"])
def test_cleanup_keeps_post_available_when_a_pack_is_locked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cleanup: str) -> None:
    mailbox = address(tmp_path)
    clock = Clock()
    manifest = Manifest(text="Letter")
    root = storage(tmp_path)
    unlink = Path.unlink

    def locked(path: Path, missing_ok: bool = False) -> None:
        if path.parent.parent == root and path.name == "manifest.json":
            raise PermissionError("Test file lock")
        unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", locked)
    letter = None
    with MailStore(tmp_path, clock=clock) as post:
        if cleanup == "failed upload":
            with pytest.raises(PostError, match="does not match"):
                post.send(mailbox, mailbox, "id", manifest_with(b"abc"), [PartStream(part_id="file", chunks=[b"abd"])])
            with closing(sqlite3.connect(root / "index.sqlite3")) as database:
                (incoming,) = database.execute("SELECT letter_id FROM letters WHERE state = 'incoming'").fetchone()
            packed_manifest = root / f"stage-{incoming}" / "manifest.json"
        else:
            letter = post.send(mailbox, mailbox, "id", manifest, [])
            post.confirm_delivery(mailbox, letter, "reader")
            post.confirm_handling(mailbox, letter, "reader")
            packed_manifest = root / f"pack-{letter}" / "manifest.json"
            clock.now += 7 * _DAY
        if cleanup != "startup expiry":
            assert post.pending(mailbox) == []
            assert post.available
    with MailStore(tmp_path, clock=clock) as post:
        assert post.pending(mailbox) == []
        assert post.send(mailbox, mailbox, "id", manifest, []) != letter
        assert packed_manifest.is_file()
    if cleanup == "failed upload":
        monkeypatch.setattr(Path, "unlink", unlink)
        with MailStore(tmp_path, clock=clock) as post:
            assert len(post.pending(mailbox)) == 1
        assert not packed_manifest.parent.exists()
        with closing(sqlite3.connect(root / "index.sqlite3")) as database:
            assert database.execute("SELECT 1 FROM letters WHERE state = 'incoming'").fetchall() == []


@pytest.mark.parametrize("fault", ["missing", "damaged", "incompatible"])
def test_bad_index_preserves_packs_and_refuses_operations(tmp_path: Path, fault: str) -> None:
    mailbox = address(tmp_path)
    root = storage(tmp_path)
    clock = Clock()
    with MailStore(tmp_path, clock=clock) as post:
        letter = post.send(mailbox, mailbox, "id", Manifest(text="Keep"), [])
    index = root / "index.sqlite3"
    original_index = None
    if fault == "missing":
        index.unlink()
    elif fault == "damaged":
        index.write_bytes(b"bad database")
    else:
        with closing(sqlite3.connect(index)) as connection, connection:
            connection.execute("PRAGMA user_version = 99")
        original_index = index.read_bytes()
    pack = root / f"pack-{letter}"
    original = (pack / "manifest.json").read_bytes()
    with pytest.raises(PostError, match=r"Post (storage|index)"):
        MailStore(tmp_path, clock=clock)
    assert (pack / "manifest.json").read_bytes() == original
    assert index.exists() == (fault != "missing")
    if original_index is not None:
        assert index.read_bytes() == original_index


def test_rebuilds_an_empty_index_without_reusing_a_cursor(tmp_path: Path) -> None:
    mailbox = address(tmp_path)
    clock = Clock()
    manifest = Manifest(text="Letter")
    with MailStore(tmp_path, clock=clock) as post:
        letter = post.send(mailbox, mailbox, "first", manifest, [])
        sequence = post.confirm_delivery(mailbox, letter, "reader").sequence
        post.confirm_handling(mailbox, letter, "reader")
        clock.now += 7 * _DAY
        assert post.pending(mailbox) == []
    with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as db, db:
        db.execute("PRAGMA user_version = 99")
        db.execute("ALTER TABLE letters ADD COLUMN obsolete TEXT")
    with MailStore(tmp_path, clock=clock) as reopened:
        letter = reopened.send(mailbox, mailbox, "second", manifest, [])
        assert [item.letter_id for item in reopened.pending(mailbox, after=sequence)] == [letter]
    with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as db:
        assert "obsolete" not in {row[1] for row in db.execute("PRAGMA table_info(letters)")}


def test_initializes_an_index_without_tables(tmp_path: Path) -> None:
    root = storage(tmp_path)
    root.mkdir(mode=0o700, parents=True)
    (root / "index.sqlite3").touch()
    mailbox = address(tmp_path)
    with MailStore(tmp_path, clock=Clock()) as post:
        letter = post.send(mailbox, mailbox, "id", Manifest(text="Letter"), [])
        assert [item.letter_id for item in post.pending(mailbox)] == [letter]


def test_refuses_a_linked_database_side_file(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.write_bytes(b"keep")
    with MailStore(tmp_path, clock=Clock()):
        pass
    os.link(outside, storage(tmp_path) / "index.sqlite3-journal")
    with pytest.raises(PostError, match="unsafe file"):
        MailStore(tmp_path, clock=Clock())
    assert outside.read_bytes() == b"keep"


@pytest.mark.parametrize("delivered", [False, True])
def test_missing_part_prevents_first_delivery_but_allows_handling_after_delivery(tmp_path: Path, delivered: bool) -> None:
    mailbox = address(tmp_path)
    clock = Clock()
    with MailStore(tmp_path, clock=clock) as post:
        letter = post.send(mailbox, mailbox, "id", manifest_with(b"abc"), [PartStream(part_id="file", chunks=[b"abc"])])
        if delivered:
            post.confirm_delivery(mailbox, letter, "session")
    (storage(tmp_path) / f"pack-{letter}" / "part-00").unlink()
    with MailStore(tmp_path, clock=clock) as post:
        with pytest.raises(PostError, match="damaged part file"):
            post.fetch(mailbox, letter)
        if delivered:
            assert post.confirm_handling(mailbox, letter, "reader").handled_by == "reader"
            assert post.pending(mailbox) == []
        else:
            with pytest.raises(PostError, match="damaged part file"):
                post.confirm_delivery(mailbox, letter, "session")
            assert post.pending(mailbox)[0].delivered_at is None


def test_registration_is_lazy_singleton_and_closes_the_store(tmp_path: Path) -> None:
    mailbox = address(tmp_path)
    with DI() as container:
        register_post(container, tmp_path)
        assert not storage(tmp_path).exists()
        post = container.require(Post)
        assert container.require(Post) is post
        assert post.pending(mailbox) == []
    with pytest.raises(PostError, match="unavailable"):
        post.pending(mailbox)
