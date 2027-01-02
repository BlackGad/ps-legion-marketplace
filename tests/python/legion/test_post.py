import errno
import hashlib
import os
import shutil
import sqlite3
import sys
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from textwrap import dedent
from threading import Barrier
from uuid import uuid4

import pytest
from legion.core._home import settings_path
from legion.core._plugin import PLUGIN_ROOT
from legion.host._post_summary import mail_summary
from legion.services.post.channels import Capabilities, Channel
from legion.services.post.letters import (
    FORMAT_FILE,
    STORE_FORMAT,
    InboxRequest,
    InboxSelection,
    Mailbox,
    Manifest,
    Part,
    PostError,
    PostServices,
    Reader,
    check_store_format,
)
from legion.services.sessions._session_store import SessionStore
from post_fixtures import open_test_post, set_test_channel
from pydantic import ValidationError

_DAY = 24 * 60 * 60
_SENDER = Reader("sender", "1000", "sender-chat")
_FIRST = Reader("keeper", "2000", "first-chat")
_SECOND = Reader("keeper", "3000", "second-chat")
_TO = Mailbox(guardian="keeper")


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def storage(home: Path) -> Path:
    return home / ".legion/service/post"


def part(data: bytes, identifier: str = "file") -> Part:
    return Part(part_id=identifier, display_name=f"{identifier}.bin", size=len(data), digest=hashlib.sha256(data).hexdigest())


def send(
    post: PostServices,
    message_id: str = "message",
    *,
    sender: Reader = _SENDER,
    destination: Mailbox = _TO,
    manifest: Manifest | None = None,
    chunks: Iterable[bytes] = (),
    reply_to: str | None = None,
) -> str:
    with post.letters.upload(sender, destination, message_id, manifest or Manifest(text="Work"), reply_to=reply_to) as upload:
        if manifest is not None and manifest.parts:
            upload.start(manifest.parts[0].part_id)
            for chunk in chunks:
                upload.write(chunk)
            upload.end()
    assert upload.letter_id is not None
    return upload.letter_id


def default_settings(home: Path) -> None:
    settings_path(home).parent.mkdir(parents=True, exist_ok=True)
    settings_path(home).write_text('{"schemaVersion":1,"agents":[]}', encoding="utf-8")


def test_two_sessions_take_in_one_write_and_holder_can_finish(tmp_path: Path) -> None:
    ready = Barrier(2, timeout=10)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=Clock()) as post, ThreadPoolExecutor(2) as workers:
        letter = send(post)

        def take(reader: Reader) -> Reader | PostError:
            ready.wait()
            try:
                assert post.letters.take(reader, letter).envelope.taken_session == reader.session
            except PostError as error:
                return error
            return reader

        result = list(workers.map(take, (_FIRST, _SECOND)))
        (winner,) = [item for item in result if isinstance(item, Reader)]
        (loser,) = [item for item in result if isinstance(item, PostError)]
        assert loser.code == "conflict"
        assert winner.session in str(loser)
        other = _SECOND if winner == _FIRST else _FIRST
        with pytest.raises(PostError, match=winner.session):
            post.letters.finish(other, letter)
        settled = post.letters.finish(winner, letter, "Work complete")
        assert settled.state == "done"
        assert settled.note == "Work complete"
        assert settled.taken_conversation == winner.conversation
        assert post.letters.finish(winner, letter, "Different note") == settled


def test_restart_preserves_new_taken_and_done_and_expires_only_done(tmp_path: Path) -> None:
    clock = Clock()
    present = {_FIRST.session, _SECOND.session}
    default_settings(tmp_path)
    with open_test_post(tmp_path, session_exists=present.__contains__, clock=clock) as post:
        new, taken, done = [send(post, message) for message in ("new", "taken", "done")]
        original = post.letters.take(_FIRST, taken)
        post.letters.take(_FIRST, done)
        post.letters.finish(_FIRST, done, "Complete")

    with open_test_post(tmp_path, session_exists=present.__contains__, clock=clock) as post:
        resumed = Reader(_FIRST.guardian, _FIRST.session, "resumed-chat")
        assert [(item.letter_id, item.state) for item in post.letters.waiting(resumed)] == [(new, "new"), (taken, "taken")]
        assert post.letters.take(resumed, taken) == original
        assert post.letters.fetch(resumed, done).envelope.note == "Complete"
        clock.now += 3 * _DAY - 1
        assert post.letters.fetch(resumed, done).envelope.state == "done"
        clock.now += 1
        with pytest.raises(PostError, match="not found"):
            post.letters.fetch(resumed, done)
        post.maintain()
        assert not (storage(tmp_path) / f"pack-{done}").exists()
        assert [item.letter_id for item in post.letters.waiting(resumed)] == [new, taken]
        assert send(post, "done") != done


def test_put_back_and_deleted_session_release_without_wait(tmp_path: Path) -> None:
    present = {_FIRST.session, _SECOND.session}
    repository = tmp_path.resolve()
    first = Reader(_FIRST.guardian, _FIRST.session, _FIRST.conversation, frozenset({repository}))
    second = Reader("other", _SECOND.session, _SECOND.conversation, frozenset({repository}))
    clock = Clock()
    with open_test_post(tmp_path, session_exists=present.__contains__, clock=clock) as post:
        letter = send(post, destination=Mailbox(repository=repository))
        post.letters.take(first, letter)
        assert [item.letter_id for item in post.letters.waiting(_SECOND)] == [letter]
        with pytest.raises(PostError, match="Read the place for this letter first"):
            post.letters.fetch(_SECOND, letter)
        with pytest.raises(PostError, match=first.session):
            post.letters.put_back(second, letter, clock.now)
        before = clock.now
        assert post.letters.put_back(_SECOND, letter, before).state == "new"
        clock.now += 1
        taken = post.letters.take(second, letter).envelope
        assert post.letters.put_back(first, letter, before) == taken
        assert taken.taken_guardian == second.guardian
        other = send(post, "other", destination=Mailbox(repository=repository))
        post.letters.take(second, other)
        present.remove(second.session)
        assert post.letters.fetch(first, letter).envelope.state == "new"
        assert [row.letter_id for row in post.letters.waiting(first, view="waiting")] == [letter, other]
        assert post.letters.take(first, letter).envelope.taken_session == first.session


def test_mailbox_label_paging_and_several_taken_letters(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        labelled = send(post, "labelled", destination=Mailbox(guardian="keeper", repository=tmp_path))
        plain = send(post, "plain")
        assert post.letters.waiting(_SENDER) == []
        (first,) = post.letters.waiting(_FIRST, limit=1)
        assert first.letter_id == labelled
        assert first.destination.repository == tmp_path.resolve()
        assert [item.letter_id for item in post.letters.waiting(_FIRST, after=first.sequence)] == [plain]
        assert post.letters.take(_FIRST, labelled).envelope.state == post.letters.take(_FIRST, plain).envelope.state == "taken"


def test_repeat_checks_content_and_reuses_receipt_across_sender_sessions(tmp_path: Path) -> None:
    original = Manifest(text="See cid:file", parts=[part(b"abc")])
    changed = Manifest(text="See cid:file", parts=[part(b"xyz")])
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post, manifest=original, chunks=[b"abc"])
        sender = Reader(_SENDER.guardian, _SECOND.session, _SECOND.conversation)
        assert send(post, sender=sender, manifest=original, chunks=[b"a", b"bc"]) == letter
        with pytest.raises(PostError, match="different letter"):
            send(post, manifest=changed, chunks=[b"xyz"])
        with pytest.raises(PostError, match="does not match"):
            send(post, manifest=original, chunks=[b"xyz"])
        with pytest.raises(PostError, match="different letter"):
            send(post, destination=Mailbox(guardian="other"), manifest=original, chunks=[b"abc"])
        (envelope,) = post.letters.waiting(_FIRST)
        assert envelope.letter_id == letter
        assert envelope.source_session == _SENDER.session


def test_simultaneous_sends_publish_one_receipt(tmp_path: Path) -> None:
    ready = Barrier(2, timeout=10)
    manifest = Manifest(text="Work", parts=[part(b"abc")])

    def chunks() -> Iterable[bytes]:
        ready.wait()
        yield b"abc"

    with open_test_post(tmp_path, session_exists=lambda _: True) as post, ThreadPoolExecutor(2) as workers:
        a, b = workers.map(lambda _: send(post, manifest=manifest, chunks=chunks()), range(2))
        assert a == b
        assert list(storage(tmp_path).glob("pack-*")) == [storage(tmp_path) / f"pack-{a}"]
        assert not list(storage(tmp_path).glob("stage-*"))


def test_replies_require_the_holder_and_return_to_the_original_guardian(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post)
        sender = Mailbox(guardian=_SENDER.guardian)
        with pytest.raises(PostError, match="Take this letter first"):
            send(post, sender=_FIRST, destination=sender, reply_to=letter)
        taken_at = post.letters.take(_FIRST, letter).envelope.taken_at
        assert taken_at is not None
        with pytest.raises(PostError, match=_FIRST.session):
            send(post, sender=_SECOND, destination=sender, reply_to=letter)
        with pytest.raises(PostError, match="original sender"):
            send(post, sender=_FIRST, reply_to=letter)
        with pytest.raises(PostError, match="has not taken"), post.letters.upload(_FIRST, sender, "released", Manifest(text="Reply"), reply_to=letter):
            post.letters.put_back(_SECOND, letter, taken_at)
        post.letters.take(_FIRST, letter)
        answer = send(post, sender=_FIRST, destination=sender, reply_to=letter)
        reply = post.letters.fetch(_SENDER, answer).envelope
        assert reply.reply_to == letter
        assert reply.reply_session == _SENDER.session
        finished = post.letters.finish(_FIRST, letter, "News will follow")
        later = send(post, "later-answer", sender=_SECOND, destination=sender, reply_to=letter)
        assert post.letters.fetch(_SENDER, later).envelope.reply_to == letter
        assert send(post, "later-answer", sender=_FIRST, destination=sender, reply_to=letter) == later
        assert send(post, "last-answer", sender=_FIRST, destination=sender, reply_to=letter) != later
        assert post.letters.fetch(_FIRST, letter).envelope == finished
        with post.letters.upload(_FIRST, sender, "during", Manifest(text="Reply"), reply_to=letter):
            pass


def test_an_upload_can_end_after_the_letter_is_done(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post)
        post.letters.take(_FIRST, letter)
        with post.letters.upload(_FIRST, Mailbox(guardian=_SENDER.guardian), "slow", Manifest(text="News"), reply_to=letter) as upload:
            post.letters.finish(_FIRST, letter)
        assert upload.letter_id is not None
        assert post.letters.fetch(_SENDER, upload.letter_id).envelope.reply_to == letter


def test_only_the_finishing_guardian_answers_a_done_letter(tmp_path: Path) -> None:
    places = frozenset({tmp_path.resolve()})
    holder = Reader("keeper", "2000", "first-chat", places)
    unread = Reader("keeper", "3000", "second-chat")
    other = Reader("other", "4000", "other-chat", places)
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post, destination=Mailbox(repository=tmp_path))
        post.letters.take(holder, letter)
        post.letters.finish(holder, letter)
        sender = Mailbox(guardian=_SENDER.guardian)
        with pytest.raises(PostError, match=r"Only the Guardian that finished it can still answer it\."):
            send(post, sender=other, destination=sender, reply_to=letter)
        assert post.letters.fetch(unread, letter).envelope.state == "done"
        send(post, sender=unread, destination=sender, reply_to=letter)


@pytest.mark.parametrize("during_upload", [False, True])
@pytest.mark.parametrize("gone", ["deleted", "expired"])
def test_an_answer_to_a_letter_that_is_gone_says_so(tmp_path: Path, gone: str, during_upload: bool) -> None:
    clock = Clock()
    default_settings(tmp_path)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        letter = send(post)
        post.letters.take(_FIRST, letter)
        post.letters.finish(_FIRST, letter)

        def remove() -> None:
            if gone == "expired":
                clock.now += 3 * _DAY
            else:
                saved = post.inbox.letter(letter).envelope
                assert post.inbox.change(InboxSelection(letter_id=letter, revision=saved.revision), "delete")

        def answer() -> None:
            with post.letters.upload(_FIRST, Mailbox(guardian=_SENDER.guardian), "late", Manifest(text="News"), reply_to=letter):
                if during_upload:
                    remove()

        if not during_upload:
            remove()
        with pytest.raises(PostError, match="deleted or its kept time has ended"):
            answer()
        assert post.letters.waiting(_SENDER) == []


@pytest.mark.parametrize("data", [b"a", b"abd", b"abcd"])
def test_rejects_bad_bytes_and_removes_stage(tmp_path: Path, data: bytes) -> None:
    manifest = Manifest(text="Work", parts=[part(b"abc")])
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        with pytest.raises(PostError, match=r"declared size|does not match"):
            send(post, manifest=manifest, chunks=[data])
        assert post.letters.waiting(_FIRST) == []
        assert not list(storage(tmp_path).glob("stage-*"))


def test_files_stay_out_of_sql_and_damage_is_reported(tmp_path: Path) -> None:
    data = b"private attachment"
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post, manifest=Manifest(text="See cid:file", parts=[part(data)]), chunks=[data])
        with post.letters.attachment(_FIRST, letter, "file").stream as stream:
            assert stream.read() == data
        assert data not in (storage(tmp_path) / "index.sqlite3").read_bytes()
        (storage(tmp_path) / f"pack-{letter}/part-0").write_bytes(b"x")
        with pytest.raises(PostError, match="damaged attachment"):
            post.letters.attachment(_FIRST, letter, "file")


@pytest.mark.parametrize("published", [False, pytest.param(True, marks=pytest.mark.skipif(sys.platform != "win32", reason="only Windows waits for a held file"))])
def test_restart_cleans_unaccepted_packs(tmp_path: Path, published: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = tmp_path / "snapshot"
    target = storage(snapshot)
    target.mkdir(parents=True, mode=0o700)
    root = storage(tmp_path)
    rename = Path.rename
    attempts = 0

    def capture(folder: Path) -> None:
        shutil.copy2(root / "index.sqlite3", target / "index.sqlite3")
        shutil.copytree(folder, target / folder.name)

    def publish(path: Path, out: Path) -> Path:
        nonlocal attempts
        if published and path.parent == root and path.name.startswith("stage-"):
            attempts += 1
            if attempts == 1:
                raise PermissionError("fixture scanner still has the stage open")
            result = rename(path, out)
            capture(result)
            return result
        return rename(path, out)

    def chunks() -> Iterable[bytes]:
        yield b"a"
        if not published:
            capture(next(root.glob("stage-*")))
        yield b"bc"

    monkeypatch.setattr(Path, "rename", publish)
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        send(post, manifest=Manifest(text="Work", parts=[part(b"abc")]), chunks=chunks())
    unrelated = target / f"pack-{uuid4().hex}"
    unrelated.mkdir()
    with open_test_post(snapshot, session_exists=lambda _: True) as post:
        assert post.letters.waiting(_FIRST) == []
        assert not list(target.glob("*-*"))
        assert send(post)


def test_disk_full_refuses_and_cleans_up(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sync = os.fsync

    def full(descriptor: int) -> None:
        if os.fstat(descriptor).st_size == 3:
            raise OSError(errno.ENOSPC, "private disk detail")
        sync(descriptor)

    monkeypatch.setattr(os, "fsync", full)
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        with pytest.raises(PostError, match="storage is full") as refused:
            send(post, manifest=Manifest(text="Work", parts=[part(b"abc")]), chunks=[b"abc"])
        assert refused.value.code == "full"
        assert post.letters.waiting(_FIRST) == []
        assert not list(storage(tmp_path).glob("stage-*"))
        assert send(post)


def test_maintenance_retries_a_file_that_is_held_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    default_settings(tmp_path)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        letter = send(post)
        post.letters.take(_FIRST, letter)
        post.letters.finish(_FIRST, letter)
        manifest = storage(tmp_path) / f"pack-{letter}/manifest.json"
        unlink = Path.unlink

        def busy(path: Path, missing_ok: bool = False) -> None:
            if path == manifest:
                raise PermissionError("fixture file is still open")
            unlink(path, missing_ok=missing_ok)

        clock.now += 3 * _DAY
        with monkeypatch.context() as fault:
            fault.setattr(Path, "unlink", busy)
            post.maintain()
            assert send(post) != letter
            with pytest.raises(PostError, match="not found"):
                post.letters.fetch(_FIRST, letter)
            assert manifest.exists()
        post.letters.waiting(_FIRST)
        assert manifest.exists()
        post.maintain()
        assert not manifest.parent.exists()


@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("missing", "Post index is missing beside stored packs"),
        ("damaged", "Legion could not read the letter store"),
        ("incompatible", "This version of Legion cannot open the letter store"),
        ("no tables", "Post storage is unavailable"),
    ],
)
def test_bad_index_preserves_storage_and_refuses_post(tmp_path: Path, fault: str, message: str) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post)
    root = storage(tmp_path)
    index = root / "index.sqlite3"
    if fault == "missing":
        index.unlink()
    elif fault == "damaged":
        index.write_bytes(b"broken")
    else:
        with closing(sqlite3.connect(index)) as db, db:
            if fault == "no tables":
                db.execute("DROP TABLE letters")
            else:
                db.execute(f"PRAGMA user_version = {STORE_FORMAT - 1}")
    with pytest.raises(PostError, match=message), open_test_post(tmp_path, session_exists=lambda _: True):
        pass
    assert (root / f"pack-{letter}/manifest.json").is_file()


def test_post_store_format_fingerprints_the_written_schema(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True), closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        statements = [row[0] for row in db.execute("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    _, _, fingerprint = (PLUGIN_ROOT / FORMAT_FILE).read_text(encoding="ascii").partition("\n")
    actual = hashlib.sha256("\n".join(statements).encode("utf-8")).hexdigest()
    assert version == STORE_FORMAT
    assert fingerprint.strip() == actual, f"Post store format {version} changed. Raise the number in post-format.txt and record the new schema fingerprint."


def test_post_uses_the_version_to_reopen_a_compatible_index(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post)
    with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as db, db:
        db.execute("CREATE INDEX extra ON letters(source)")
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        assert post.letters.fetch(_FIRST, letter).envelope.letter_id == letter


def test_post_starts_fresh_after_a_format_change_without_pending_mail(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post)
        post.letters.take(_FIRST, letter)
        post.letters.finish(_FIRST, letter)
        set_test_channel(post, Channel(id="demo", name="Demo", mode="simple", capabilities=Capabilities(incoming=frozenset({"text"}), modes=frozenset({"simple"}))))
    with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as db, db:
        db.execute(f"PRAGMA user_version = {STORE_FORMAT - 1}")
    pack = storage(tmp_path) / f"pack-{letter}"
    assert pack.is_dir()
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        assert not post.inbox.envelopes(finished=True)
        assert not post.channels.channel_list()
        assert not pack.exists()
        assert send(post) != letter


def test_empty_index_initializes_when_opened(tmp_path: Path) -> None:
    opening = open_test_post(tmp_path, session_exists=lambda _: True)
    assert not storage(tmp_path).exists()
    storage(tmp_path).mkdir(parents=True, mode=0o700)
    with closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as db, db:
        db.execute("PRAGMA user_version = 2")
    with opening as post:
        assert send(post)
    with pytest.raises(PostError, match="unavailable"):
        post.letters.waiting(_FIRST)


def make_format_two_index(home: Path) -> Path:
    root = storage(home)
    root.mkdir(parents=True, mode=0o700)
    index = root / "index.sqlite3"
    # The complete index schema shipped in Legion 0.54.0.
    with closing(sqlite3.connect(index)) as db:
        db.executescript(
            dedent("""\
        CREATE TABLE letters (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            letter_id TEXT NOT NULL UNIQUE CHECK(length(letter_id) = 32 AND letter_id NOT GLOB '*[^0-9a-f]*'),
            source TEXT NOT NULL,
            destination TEXT NOT NULL,
            message_id TEXT NOT NULL,
            reply_to TEXT,
            state TEXT NOT NULL CHECK(state IN ('incoming', 'pending', 'delivered', 'handled')),
            saved_at REAL CHECK((state = 'incoming') = (saved_at IS NULL)),
            manifest_digest TEXT NOT NULL,
            size INTEGER NOT NULL CHECK(size >= 0),
            part_count INTEGER NOT NULL CHECK(part_count BETWEEN 0 AND 16),
            delivered_at REAL,
            delivered_by TEXT,
            handled_at REAL,
            handled_by TEXT
        );
        CREATE INDEX pending ON letters(destination, sequence) WHERE state IN ('pending', 'delivered');
        CREATE INDEX handled ON letters(handled_at) WHERE handled_at IS NOT NULL;
        CREATE UNIQUE INDEX repeats ON letters(source, message_id) WHERE state != 'incoming';
        PRAGMA user_version = 2;""")
        )
    return index


def add_format_two_letter(index: Path, letter_id: str, state: str) -> None:
    accepted = state != "incoming"
    taken = 2.0 if state in ("delivered", "handled") else None
    handled = 3.0 if state == "handled" else None
    with closing(sqlite3.connect(index)) as db, db:
        # A state that 0.54.0 never wrote has to pass its CHECK.
        db.execute("PRAGMA ignore_check_constraints = ON")
        db.execute(
            """INSERT INTO letters(letter_id, source, destination, message_id, state, saved_at, manifest_digest, size, part_count,
                                   delivered_at, delivered_by, handled_at, handled_by)
               VALUES (?, 'sender@repo', 'keeper@repo', ?, ?, ?, 'fixture', 0, 0, ?, ?, ?, ?)""",
            [letter_id, letter_id, state, 1.0 if accepted else None, taken, taken and "1000", handled, handled and "1000"],
        )


def add_format_two_pack(home: Path, letter_id: str) -> Path:
    pack = storage(home) / f"pack-{letter_id}"
    pack.mkdir()
    (pack / "manifest.json").write_text("{}", encoding="utf-8")
    (pack / "part-00").write_bytes(b"data")
    return pack


@pytest.mark.parametrize(
    ("states", "packs"),
    [
        pytest.param([], 0, id="empty"),
        pytest.param(["handled"], 0, id="finished"),
        pytest.param(["handled", "handled"], 2, id="finished-with-packs"),
    ],
)
def test_post_starts_fresh_from_a_format_two_store_with_nothing_open(tmp_path: Path, states: list[str], packs: int) -> None:
    index = make_format_two_index(tmp_path)
    for number, state in enumerate(states):
        add_format_two_letter(index, f"{number:032x}", state)
    folders = [add_format_two_pack(tmp_path, f"{number:032x}") for number in range(packs)]
    notice = check_store_format(tmp_path, {STORE_FORMAT})
    if states:
        assert notice == "This update stores letters in a new way. When Post starts, it will remove finished letters and receipts."
    else:
        assert notice is None
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        assert not post.inbox.envelopes(finished=True)
        assert not any(folder.exists() for folder in folders)
        letter = send(post)
        assert [item.letter_id for item in post.letters.waiting(_FIRST)] == [letter]


@pytest.mark.parametrize("own_program", [False, True])
def test_store_update_identifies_channels_from_the_summary_view(tmp_path: Path, own_program: bool) -> None:
    folder = storage(tmp_path)
    folder.mkdir(parents=True)
    with closing(sqlite3.connect(folder / "index.sqlite3")) as db, db:
        db.execute("PRAGMA user_version = 99")
        db.execute("CREATE VIEW post_update_letters AS SELECT NULL AS destination, NULL AS taken_guardian WHERE 0")
        db.execute("CREATE VIEW post_update_outgoing AS SELECT 1 WHERE 0")
        db.execute("CREATE TABLE channel_flags (name TEXT, own_program INTEGER)")
        db.execute("INSERT INTO channel_flags VALUES ('Example', ?)", [own_program])
        db.execute("CREATE VIEW post_update_channels AS SELECT name, own_program FROM channel_flags")

    notice = check_store_format(tmp_path, {STORE_FORMAT})

    assert notice is not None
    channel = "own program" if own_program else "channel"
    assert f"Connect these again after updating ({channel} Example)." in notice
    assert ("Stop their old keys at the provider." in notice) == (not own_program)


@pytest.mark.parametrize(
    ("state", "message"),
    [
        pytest.param("pending", "This version of Legion cannot open the letter store", id="new"),
        pytest.param("delivered", "This version of Legion cannot open the letter store", id="taken"),
        pytest.param("incoming", "This version of Legion cannot open the letter store", id="unfinished-upload"),
        pytest.param("archived", "Legion could not read the letter store", id="unknown"),
    ],
)
def test_post_keeps_a_format_two_store_with_an_open_letter(tmp_path: Path, state: str, message: str) -> None:
    index = make_format_two_index(tmp_path)
    add_format_two_letter(index, "a" * 32, "handled")
    add_format_two_letter(index, "b" * 32, state)
    folders = [add_format_two_pack(tmp_path, letter * 32) for letter in "ab"]
    before = index.read_bytes()
    with pytest.raises(PostError, match="Legion could not read the letter store"):
        check_store_format(tmp_path, {STORE_FORMAT})
    with pytest.raises(PostError, match=message), open_test_post(tmp_path, session_exists=lambda _: True):
        pass
    assert index.read_bytes() == before
    assert all(folder.is_dir() for folder in folders)


@pytest.mark.parametrize(
    ("states", "packs", "extra_table"),
    [
        pytest.param([], 1, False, id="pack-beside-an-empty-table"),
        pytest.param(["handled"], 2, False, id="pack-without-a-letter"),
        pytest.param(["handled"], 1, True, id="another-table"),
        pytest.param([], 0, True, id="another-table-beside-an-empty-one"),
    ],
)
def test_post_keeps_a_format_two_store_that_is_not_surely_finished(tmp_path: Path, states: list[str], packs: int, extra_table: bool) -> None:
    index = make_format_two_index(tmp_path)
    for number, state in enumerate(states):
        add_format_two_letter(index, f"{number:032x}", state)
    if extra_table:
        with closing(sqlite3.connect(index)) as db, db:
            db.execute("CREATE TABLE letters_copy AS SELECT * FROM letters")
    folders = [add_format_two_pack(tmp_path, f"{number:032x}") for number in range(packs)]
    before = index.read_bytes()
    with pytest.raises(PostError, match="Legion could not read the letter store"):
        check_store_format(tmp_path, {STORE_FORMAT})
    with pytest.raises(PostError, match="This version of Legion cannot open the letter store"), open_test_post(tmp_path, session_exists=lambda _: True):
        pass
    assert index.read_bytes() == before
    assert all(folder.is_dir() for folder in folders)


@pytest.mark.parametrize(
    ("kind", "pack", "outcome", "settled", "superseded", "failure"),
    [
        pytest.param("command", None, "pending", None, None, None, id="command-without-command"),
        pytest.param("reaction", None, "pending", None, None, None, id="reaction-without-emoji-or-target"),
        pytest.param("message", None, "pending", None, None, None, id="message-without-pack"),
        pytest.param("message", "pack", "retry", 1, None, None, id="retry-already-settled"),
        pytest.param("message", "pack", "pending", None, "replaced", None, id="replaced-while-waiting"),
        pytest.param("message", "pack", "arrived", 1, None, "expired", id="arrived-with-failure"),
    ],
)
def test_entries_reject_inconsistent_rows(tmp_path: Path, kind: str, pack: str | None, outcome: str, settled: int | None, superseded: str | None, failure: str | None) -> None:
    with (
        open_test_post(tmp_path, session_exists=lambda _: True),
        closing(sqlite3.connect(storage(tmp_path) / "index.sqlite3")) as db,
        pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"),
    ):
        db.execute(
            """INSERT INTO entries(id, channel, topic, needs_text, needs_files, created, due, kind, pack, outcome, settled, superseded, failure_code)
               VALUES ('entry', 'channel', 'topic', 0, 0, 1, 1, ?, ?, ?, ?, ?, ?)""",
            [kind, pack, outcome, settled, superseded, failure],
        )


def test_post_recovers_when_index_becomes_readable_again(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True) as post:
        letter = send(post)
        index = storage(tmp_path) / "index.sqlite3"
        moved = index.rename(index.with_suffix(".away"))
        with pytest.raises(PostError, match="Post storage is unavailable"):
            post.letters.waiting(_FIRST)
        moved.rename(index)
        assert [item.letter_id for item in post.letters.waiting(_FIRST)] == [letter]


def test_unsafe_index_is_refused_and_names_and_text_are_display_only(tmp_path: Path) -> None:
    with open_test_post(tmp_path, session_exists=lambda _: True):
        pass
    outside = tmp_path / "outside"
    outside.write_bytes(b"keep")
    os.link(outside, storage(tmp_path) / "index.sqlite3-journal")
    with pytest.raises(PostError, match="unsafe file"), open_test_post(tmp_path, session_exists=lambda _: True):
        pass
    assert outside.read_bytes() == b"keep"
    attachment = Part(part_id="file", display_name="../folder\\file:\x7f" + "x" * 256, size=0, digest=part(b"").digest)
    assert attachment.display_name == ".._folder_file__" + "x" * 256
    with pytest.raises(ValidationError, match="Duplicate part"):
        Manifest(text="", parts=[part(b""), part(b"")])
    for text in ("file:///local", "cid:missing"):
        assert Manifest(text=text).text == text


def test_attention_reasons_are_shared_by_listing_and_count(tmp_path: Path) -> None:
    clock = Clock()
    clock.now += 10 * _DAY
    with open_test_post(
        tmp_path, session_exists=lambda _: True, clock=clock, known=lambda address: address.guardian == "keeper", activity=lambda _: datetime.fromtimestamp(clock.now - 2 * _DAY, UTC)
    ) as post:
        waiting = send(post, "waiting")
        taken = send(post, "taken")
        post.letters.take(_FIRST, taken)
        unaddressed = send(post, "unaddressed", destination=Mailbox())
        disappeared = send(post, "deleted-recipient", destination=Mailbox(guardian="moss"))
        gone_folder = send(post, "deleted-folder", destination=Mailbox(repository=tmp_path / "gone"))
        clock.now += _DAY
        recent = send(post, "recent")

        inbox = post.inbox
        attention = inbox.list(InboxRequest(action="list"))
        expected = {
            waiting: "Waiting since yesterday",
            taken: "Taken by keeper, last active 2 days ago",
            unaddressed: "Choose a Guardian",
            disappeared: "moss is deleted",
            gone_folder: "gone is deleted",
        }
        assert {row.letter_id: row.reason for row in attention.letters} == expected
        preview = post.inbox.ids()
        assert preview.count == attention.total
        assert preview.ids == list(reversed(expected))
        assert attention.other_count == 1
        assert [row.letter_id for row in inbox.list(InboxRequest(action="all")).letters] == [*expected, recent]


def test_unreadable_session_keeps_its_letter_taken_in_inbox_and_context(tmp_path: Path) -> None:
    def unreadable(_session: str) -> bool:
        raise OSError("Session record cannot be read")

    clock = Clock()
    with open_test_post(tmp_path, session_exists=unreadable, known=lambda _: True, clock=clock) as post:
        identifier = send(post)
        clock.now += _DAY
        post.letters.take(_FIRST, identifier)

        listing = post.inbox.list(InboxRequest(action="all"))
        assert [(row.letter_id, row.state) for row in listing.letters] == [(identifier, "taken")]
        attention = post.inbox.ids()
        assert attention.count == 0
        assert attention.ids == []
        summary = mail_summary(post.letters, post.channels, SessionStore(tmp_path), _SECOND, None)
        assert f"Taken by other sessions:\n- {identifier}" in summary


def test_inbox_changes_hold_the_revision_and_preserve_repeat_addresses(tmp_path: Path) -> None:
    clock = Clock()
    original = Mailbox(guardian="keeper", repository=tmp_path)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, known=lambda _: True) as post:
        letter_id = send(post, destination=original)
        new = post.inbox.letter(letter_id).envelope
        taken = post.letters.take(_FIRST, letter_id).envelope
        stale = InboxSelection(letter_id=letter_id, revision=new.revision)
        assert post.inbox.change(stale, "delete") is False

        clock.now += _DAY
        inbox = post.inbox
        post.letters.put_back(_FIRST, letter_id, taken.taken_at or 0)
        assert post.inbox.letter(letter_id).envelope.revision == new.revision
        assert inbox.list(InboxRequest(action="list")).letters == []
        clock.now += _DAY
        assert [row.letter_id for row in inbox.list(InboxRequest(action="list")).letters] == [letter_id]
        current = post.inbox.letter(letter_id).envelope
        latest = InboxSelection(letter_id=letter_id, revision=current.revision)
        assert post.inbox.change(latest, "give", "moss")
        moved = post.inbox.letter(letter_id).envelope
        assert (moved.state, moved.source, moved.destination.guardian) == ("new", Mailbox(guardian="sender"), "moss")
        assert moved.authority == "information"
        assert moved.destination.repository == tmp_path
        assert not inbox.list(InboxRequest(action="list")).letters
        assert send(post, destination=original) == letter_id
        assert post.inbox.change(InboxSelection(letter_id=letter_id, revision=moved.revision), "delete")
        assert not (storage(tmp_path) / f"pack-{letter_id}").exists()

    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as reopened:
        assert send(reopened, destination=original) == letter_id
        assert not reopened.inbox.envelopes()
        clock.now += 3 * _DAY
        assert send(reopened, destination=original) != letter_id


def test_finished_deletion_skips_gone_and_later_letters(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        ids = [send(post, f"message-{number}") for number in range(3)]
        for identifier in ids[:2]:
            post.letters.take(_FIRST, identifier)
            post.letters.finish(_FIRST, identifier, "Done")
        page = post.inbox.list(InboxRequest(action="finished"))
        assert page.read_at is not None
        assert page.finished_bytes == 8
        gone = page.letters[1]
        assert post.inbox.change(InboxSelection(letter_id=gone.letter_id, revision=gone.revision), "delete")
        clock.now += 1
        post.letters.take(_FIRST, ids[2])
        post.letters.finish(_FIRST, ids[2])
        assert post.inbox.delete_finished(0, page.read_at)
        assert [row.letter_id for row in post.inbox.envelopes(finished=True)] == [ids[2]]


def test_guardian_inbox_lists_stop_at_one_hundred_and_report_the_total(tmp_path: Path) -> None:
    clock = Clock()
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, known=lambda _: False) as post:
        ids = [send(post, f"message-{i}") for i in range(101)]
        inbox = post.inbox
        waiting = inbox.list(InboxRequest(action="list"), owner=False)
        assert waiting.total == len(ids)
        assert [row.letter_id for row in waiting.letters] == ids[:100]
        assert [row.letter_id for row in inbox.list(InboxRequest(action="all")).letters] == ids
        for letter_id in ids:
            post.letters.take(_FIRST, letter_id)
            post.letters.finish(_FIRST, letter_id)
        finished = inbox.list(InboxRequest(action="finished"), owner=False)
        assert finished.total == len(ids)
        assert len(finished.letters) == 100
        assert finished.finished_bytes == 0
        assert finished.read_at is None
