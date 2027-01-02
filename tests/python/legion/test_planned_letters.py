import errno
import hashlib
import os
import sqlite3
import subprocess
import sys
from dataclasses import replace
from datetime import (
    UTC,
    datetime,
    timedelta,
    timezone,
)
from pathlib import Path
from types import TracebackType
from typing import BinaryIO, Literal
from unittest.mock import patch

import pytest

from legion.core import _files
from legion.core._launch_record import GuardianLaunch
from legion.core._launch_writer import publish_launch
from legion.host._post_notices import PostNotices
from legion.services.post.letters import (
    BLOCK_BYTES,
    STORE_FORMAT,
    InboxRequest,
    Mailbox,
    Manifest,
    Part,
    PostError,
    PostServices,
    Reader,
    check_store_format,
)
from legion.services.sessions._session_store import SessionStore
from post_fixtures import caller, mailbox
from post_fixtures import open_test_post as post_services
from waiting import eventually

WRITER = Reader("keeper", "first", "conversation")
RECEIVER = Reader("river", "second", "conversation")
DESTINATION = Mailbox(guardian=RECEIVER.guardian)
NOW = datetime(2027, 1, 5, 8, tzinfo=UTC)
DUE = datetime(2027, 1, 5, 9, tzinfo=timezone(timedelta(hours=1))) + timedelta(minutes=1)
DATA = b"invoice bytes"
INVOICE = Part(part_id="invoice", display_name="invoice.pdf", size=len(DATA), digest=hashlib.sha256(DATA).hexdigest())


def plan(post: PostServices, *, at: datetime = DUE, text: str = "Pay the invoice", parts: list[Part] | None = None, message_id: str = "invoice") -> str:
    with post.planned.plan(WRITER, DESTINATION, at, Manifest(text=text, parts=parts or []), message_id=message_id) as upload:
        for part in parts or []:
            upload.start(part.part_id)
            upload.write(DATA)
            upload.end()
    assert upload.letter_id is not None
    return upload.letter_id


def pack(home: Path, letter_id: str) -> Path:
    return home / ".legion" / "service" / "planned" / f"pack-{letter_id}"


def hold_retirement(monkeypatch: pytest.MonkeyPatch) -> None:
    move = _files.move

    def held(source: Path, destination: Path, **options: bool) -> Path:
        if destination.name.startswith("retired-"):
            raise PermissionError(errno.EACCES, "file held open", source)
        return move(source, destination, **options)

    monkeypatch.setattr(_files, "move", held)


@pytest.mark.parametrize("error_number", [errno.EACCES, errno.EIO])
def test_a_held_part_waits_and_the_rest_of_the_mail_goes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, error_number: int) -> None:
    now = NOW.timestamp()
    original = _files.open_read
    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        waiting = plan(post, parts=[INVOICE])
        other = plan(post, message_id="other")
        later = plan(post, at=DUE + timedelta(seconds=1), message_id="later")
        path = pack(tmp_path, waiting) / "part-0"

        def hold(file: Path, *, raw: bool = False) -> BinaryIO:
            if file == path:
                raise OSError(error_number, "fixture read failed", file)
            return original(file, raw=raw)

        now = DUE.timestamp()
        with monkeypatch.context() as held:
            held.setattr(_files, "open_read", hold)
            post.maintain()
            post.maintain()
            assert [item.message_id for item in post.letters.waiting(RECEIVER)] == [other]
            row = post.planned.list()[waiting]
            with pytest.raises(PostError) as read_error:
                post.planned.read(waiting, part_id=INVOICE.part_id)
        now += 1
        post.maintain()
        arrived = post.letters.waiting(RECEIVER)
        assert [letter.message_id for letter in arrived] == [other, later, waiting]
        assert post.letters.fetch(RECEIVER, arrived[-1].letter_id).manifest.parts == [INVOICE]
        assert row is not None
        assert not isinstance(row, str)
        reason = "The file invoice.pdf is in use. Try again." if error_number == errno.EACCES else "Post could not read file invoice.pdf. Try again."
        assert row.waiting_reason == reason
        assert str(read_error.value) == reason
        assert reason in caplog.text
        assert sum(waiting in message for message in caplog.messages) == 1


def test_a_held_manifest_asks_to_try_again_then_clears_its_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    original = _files.read_bytes
    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=NOW.timestamp) as post:
        letter_id = plan(post)

        def hold(file: Path) -> bytes:
            if file == pack(tmp_path, letter_id) / "manifest.json":
                raise PermissionError(errno.EACCES, "file held", file)
            return original(file)

        with monkeypatch.context() as held:
            held.setattr(_files, "read_bytes", hold)
            post.maintain()
            with pytest.raises(PostError, match=r"^Try again\.$"):
                post.planned.read(letter_id)
            assert post.planned.list()[letter_id] == "Try again."
        post.maintain()
        assert post.planned.list()[letter_id] == post.planned.read(letter_id)
        monkeypatch.setattr(_files, "read_bytes", hold)
        post.maintain()
        assert sum(letter_id in message for message in caplog.messages) == 2


def test_a_failed_index_write_releases_only_a_pack_with_no_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = NOW.timestamp()
    original = sqlite3.connect

    def connect(database: str, *, uri: bool, timeout: float) -> sqlite3.Connection:
        db = original(database, uri=uri, timeout=timeout)
        db.set_authorizer(lambda action, table, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_INSERT and table == "receipts" else sqlite3.SQLITE_OK)
        return db

    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        letter_id = plan(post, parts=[INVOICE])
        now = DUE.timestamp()
        with monkeypatch.context() as failed:
            failed.setattr(sqlite3, "connect", connect)
            post.maintain()
            post.maintain()
            assert list((pack(tmp_path, letter_id).parent.parent / "post").glob("pack-*")) == []
            assert letter_id in post.planned.list()
        post.maintain()
        assert [item.message_id for item in post.letters.waiting(RECEIVER)] == [letter_id]


def test_a_failed_flush_after_publishing_leaves_no_post_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = NOW.timestamp()
    move = _files.move

    def publish(source: Path, destination: Path, **options: bool) -> Path:
        moved = move(source, destination, **options)
        if destination.parent.name == "post":
            raise OSError(errno.ENOSPC, "flush failed")
        return moved

    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        letter_id = plan(post, parts=[INVOICE])
        now = DUE.timestamp()
        with monkeypatch.context() as failed:
            failed.setattr(_files, "move", publish)
            post.maintain()
            assert list((pack(tmp_path, letter_id).parent.parent / "post").glob("pack-*")) == []
            assert letter_id in post.planned.list()
        post.maintain()
        assert [item.message_id for item in post.letters.waiting(RECEIVER)] == [letter_id]


def test_a_commit_reported_as_failed_keeps_the_accepted_letter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = NOW.timestamp()
    original = sqlite3.connect
    reported_failure = False

    class CommitError(sqlite3.Connection):
        def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None) -> Literal[False]:
            nonlocal reported_failure
            wrote = self.in_transaction and self.total_changes > 0
            result = super().__exit__(exc_type, exc, traceback)
            if exc_type is None and wrote and not reported_failure:
                reported_failure = True
                raise sqlite3.OperationalError("commit succeeded before reporting an error")
            return result

    def connect(database: str, *, uri: bool, timeout: float) -> sqlite3.Connection:
        return original(database, uri=uri, timeout=timeout, factory=CommitError)

    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        letter_id = plan(post, parts=[INVOICE])
        now = DUE.timestamp()
        with monkeypatch.context() as failed:
            failed.setattr(sqlite3, "connect", connect)
            post.maintain()
            assert reported_failure
            assert pack(tmp_path, letter_id).exists()
        post.maintain()
        [received] = post.letters.waiting(RECEIVER)
        assert received.message_id == letter_id
        assert not pack(tmp_path, letter_id).exists()
        with post.letters.attachment(RECEIVER, received.letter_id, INVOICE.part_id).stream as source:
            assert source.read() == DATA


@pytest.mark.parametrize("cancel_read", [1, 2])
def test_cancel_during_attachment_read_sends_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, cancel_read: int) -> None:
    now = NOW.timestamp()
    original = _files.open_read
    reads = 0
    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        letter_id = plan(post, parts=[INVOICE])

        def cancel(file: Path, *, raw: bool = False) -> BinaryIO:
            nonlocal reads
            if file == pack(tmp_path, letter_id) / "part-0":
                reads += 1
                if reads == cancel_read:
                    post.planned.delete(letter_id)
            return original(file, raw=raw)

        monkeypatch.setattr(_files, "open_read", cancel)
        now = DUE.timestamp()
        post.maintain()
        assert post.letters.waiting(RECEIVER) == []
        assert post.planned.list() == {}
        assert letter_id not in caplog.text


@pytest.mark.parametrize("before_start", [True, False])
def test_planned_storage_failure_leaves_post_available_and_cleaning(tmp_path: Path, before_start: bool, caplog: pytest.LogCaptureFixture) -> None:
    now = NOW.timestamp()
    root = pack(tmp_path, "unused").parent
    if before_start:
        root.parent.mkdir(parents=True)
        root.touch()
    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        with post.letters.upload(WRITER, DESTINATION, "ordinary", Manifest(text="Ordinary letter")) as upload:
            pass
        assert upload.letter_id is not None
        if not before_start:
            root.rmdir()
            root.touch()
        now += 4 * 86400
        post.maintain()
        with pytest.raises(PostError, match="Planned letters are unavailable"):
            post.planned.list()
        assert "Planned letters are unavailable" in caplog.text
        with post.letters.upload(WRITER, DESTINATION, "ordinary", Manifest(text="After expiry")) as fresh:
            pass
        assert fresh.letter_id != upload.letter_id


def test_due_letters_arrive_by_time_then_id(tmp_path: Path) -> None:
    now = NOW.timestamp()
    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        names = {plan(post, at=DUE, message_id=name): name for name in ("one", "two", "three")}
        ids = sorted(names)
        post.planned.delete(ids[-1])
        plan(post, at=DUE - timedelta(seconds=30), message_id=names[ids[-1]])
        now = DUE.timestamp()
        post.maintain()
        rows = post.letters.waiting(RECEIVER)
        assert [row.message_id for row in rows] == [ids[-1], *ids[:2]]


def test_a_letter_mentions_its_planned_time_only_after_a_minute(tmp_path: Path) -> None:
    now = NOW.timestamp()
    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        on_time = plan(post)
        late = plan(post, at=DUE - timedelta(seconds=30), message_id="late")
        now = DUE.timestamp() + 60
        post.maintain()
        text = {row.message_id: post.letters.fetch(RECEIVER, row.letter_id).manifest.text for row in post.letters.waiting(RECEIVER)}
        assert text[on_time] == "Pay the invoice"
        assert "Planned for" in text[late]


@pytest.mark.parametrize("during_copy", [False, True])
def test_stopping_leaves_the_current_plan_or_next_plan_to_resume(tmp_path: Path, during_copy: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    now = NOW.timestamp()
    data = b"x" * (3 * BLOCK_BYTES)
    part = INVOICE.model_copy(update={"size": len(data), "digest": hashlib.sha256(data).hexdigest()})
    original = _files.open_read
    readings = 0
    notices: list[Reader] = []

    def notice(_address: Mailbox, writer: Reader) -> bool:
        notices.append(writer)
        if not during_copy:
            post.stop_maintenance()
        return False

    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now, planned_notice=notice) as post:
        with post.planned.plan(WRITER, DESTINATION, DUE, Manifest(text="With file", parts=[part])) as upload:
            upload.start(part.part_id)
            upload.write(data)
            upload.end()
        first = upload.letter_id
        assert first is not None
        second = plan(post, at=DUE + timedelta(seconds=1))

        def open_read(file: Path, *, raw: bool = False) -> BinaryIO:
            nonlocal readings
            stream = original(file, raw=raw)
            if during_copy and file == pack(tmp_path, first) / "part-0":
                readings += 1
                if readings == 2:
                    read = stream.read

                    def stop_after_block(size: int = -1) -> bytes:
                        post.stop_maintenance()
                        return read(size)

                    monkeypatch.setattr(stream, "read", stop_after_block)
            return stream

        monkeypatch.setattr(_files, "open_read", open_read)
        now = DUE.timestamp() + 5
        post.maintain()
        assert set(post.planned.list()) == ({first, second} if during_copy else {second})
        assert len(post.letters.waiting(RECEIVER)) == (0 if during_copy else 1)
        assert len(notices) == (0 if during_copy else 1)


def test_one_receipt_read_covers_the_tick(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = sqlite3.connect
    queries: list[str] = []

    def connect(database: str, *, uri: bool, timeout: float) -> sqlite3.Connection:
        db = original(database, uri=uri, timeout=timeout)
        db.set_trace_callback(queries.append)
        return db

    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=NOW.timestamp) as post:
        for name in ("one", "two", "three"):
            plan(post, message_id=name)
        monkeypatch.setattr(sqlite3, "connect", connect)
        post.maintain()
        assert sum(query.startswith("SELECT") and "FROM receipts" in query for query in queries) == 1


def test_planned_notice_handles_a_window_lookup_failure(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    notices = PostNotices(SessionStore(tmp_path), lambda *_: True, lambda _: True)
    with patch("legion.host._post_notices.session_launches", side_effect=OSError):
        assert not notices.planned(DESTINATION, WRITER)
    assert "Letter saved; wake failed." in caplog.messages


def test_plans_retain_their_time_and_copied_files_across_restart(tmp_path: Path) -> None:
    now = NOW.timestamp()
    notices: list[Reader] = []

    def notice(destination: Mailbox, writer: Reader) -> bool:
        assert destination == DESTINATION
        notices.append(writer)
        return False

    with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: True, clock=lambda: now, planned_notice=notice) as post:
        letter_id = plan(post, parts=[INVOICE])
        assert plan(post, parts=[INVOICE]) == letter_id
        with pytest.raises(PostError, match="different letter"):
            plan(post, text="A different letter")
        with pytest.raises(PostError, match="Choose a later time"):
            plan(post, at=NOW, message_id="past")
        with pytest.raises(PostError, match="Write what the letter should say"):
            plan(post, text="", message_id="empty")

    with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: True, clock=lambda: now, planned_notice=notice) as post:
        assert list(post.planned.list()) == [letter_id]
        item = post.planned.read(letter_id)
        assert item.at.isoformat() == DUE.isoformat()
        assert item.text == "Pay the invoice"
        attachment = post.planned.read(letter_id, part_id=INVOICE.part_id)
        with attachment.stream as source:
            assert source.read() == DATA
        now -= 3600
        post.maintain()
        assert post.letters.waiting(RECEIVER) == []
        now = DUE.timestamp() + 3600
        post.maintain()
        [arrived] = post.letters.waiting(RECEIVER)
        letter = post.letters.fetch(RECEIVER, arrived.letter_id)
        assert arrived.message_id == letter_id
        assert arrived.authority == "information"
        assert letter.manifest.text == "Pay the invoice\n\nPlanned for Tue 5 Jan 2027, 09:01 · File: invoice.pdf"
        with post.letters.attachment(RECEIVER, arrived.letter_id, INVOICE.part_id).stream as source:
            assert source.read() == DATA
        assert notices == [WRITER]
        assert post.planned.list() == {}
        assert post.inbox.ids().count == 0
        now += 86400
        assert post.inbox.ids().ids == [arrived.letter_id]
        now = NOW.timestamp()
        post.maintain()
        assert post.letters.waiting(RECEIVER) == [arrived]


def test_corrupt_plans_are_visible_and_deletable_and_corrupt_files_do_not_stop_delivery(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    now = NOW.timestamp()
    other = INVOICE.model_copy(update={"part_id": "other", "display_name": "other.pdf"})
    with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: True, clock=lambda: now) as post:
        unreadable, damaged = sorted(plan(post, message_id=name, parts=[INVOICE, other]) for name in ("one", "two"))
        (pack(tmp_path, unreadable) / "manifest.json").write_text("broken", encoding="utf-8")
        (pack(tmp_path, damaged) / "part-0").write_bytes(b"!" * len(DATA))
        now = DUE.timestamp()
        post.maintain()
        assert unreadable in caplog.text
        assert post.planned.list() == {unreadable: None}
        with pytest.raises(PostError, match="This planned letter cannot be read"):
            post.planned.read(unreadable)
        [arrived] = post.letters.waiting(RECEIVER)
        letter = post.letters.fetch(RECEIVER, arrived.letter_id)
        assert letter.manifest.text == "Pay the invoice\n\nThe file invoice.pdf could not be read."
        assert letter.manifest.parts == [other]
        post.planned.delete(unreadable)
        assert not pack(tmp_path, unreadable).exists()
        with pytest.raises(PostError, match="This planned letter is gone"):
            post.planned.delete(unreadable)


def test_a_failed_save_is_invisible_and_post_failure_keeps_due_letters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = NOW.timestamp()

    def full(source: Path, _destination: Path, **_options: bool) -> Path:
        raise OSError(errno.ENOSPC, "disk full", source)

    with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: True, clock=lambda: now) as post:
        with pytest.raises(PostError, match=r"invoice\.pdf"):
            plan(post, parts=[INVOICE.model_copy(update={"digest": "0" * 64})])
        with monkeypatch.context() as failure:
            failure.setattr(_files, "move", full)
            with pytest.raises(PostError, match="Post storage is full"):
                plan(post)
        assert post.planned.list() == {}
        letter_id = plan(post)
        now = DUE.timestamp()
        with monkeypatch.context() as failure:
            failure.setattr(_files, "move", full)
            post.maintain()
            assert letter_id in post.planned.list()
            assert post.letters.waiting(RECEIVER) == []
        post.maintain()
        assert len(post.letters.waiting(RECEIVER)) == 1
        assert post.planned.list() == {}


def test_a_plan_can_be_deleted_and_a_deleted_guardian_still_receives_letters(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = NOW.timestamp()
    known = True

    with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: known, clock=lambda: now) as post:
        cancelled = plan(post, message_id="cancelled", parts=[INVOICE])
        still_due = plan(post)
        with monkeypatch.context() as failure:
            hold_retirement(failure)
            with pytest.raises(PostError, match="Try again"):
                post.planned.delete(cancelled)
            assert post.planned.read(cancelled).parts == [INVOICE]
        post.planned.delete(cancelled)
        assert not pack(tmp_path, cancelled).exists()
        known = False
        now = DUE.timestamp()
        post.maintain()
        [arrived] = post.letters.waiting(RECEIVER)
        assert arrived.message_id == still_due
        [row] = post.inbox.list(InboxRequest(action="list")).letters
        assert row.letter_id == arrived.letter_id
        assert row.reason == "river is deleted"


def test_a_plan_wakes_its_open_window_or_the_receivers_open_sessions(tmp_path: Path) -> None:
    repo = mailbox(tmp_path, "target")
    sessions = SessionStore(tmp_path)
    older = caller(tmp_path, repo)
    conversation = sessions.create_conversation(older.session_id, older.tool, older.account, repo)
    planning = replace(older, launch_id="a" * 32, conversation_id=conversation.id)
    publish_launch(tmp_path, planning)
    peer = caller(tmp_path, repo)
    woken: list[str] = []
    opened = True
    now = NOW.timestamp()

    def wake(launch: GuardianLaunch, *_args: object) -> bool:
        woken.append(launch.conversation_id)
        return True

    notice = PostNotices(sessions, wake, lambda launch: launch != planning or opened)
    writer = Reader(planning.guardian, planning.session_id, planning.conversation_id)
    address = Mailbox(guardian=planning.guardian, repository=repo)
    with post_services(tmp_path, session_exists=sessions.session_exists, clock=lambda: now, planned_notice=notice.planned) as post:
        with post.planned.plan(writer, address, DUE, Manifest(text="First letter")):
            pass
        with post.planned.plan(writer, address, DUE + timedelta(minutes=1), Manifest(text="Second letter")):
            pass
        assert post.inbox.ids().count == 0
        now = DUE.timestamp()
        post.maintain()
        eventually(lambda: woken, "the planning window to be woken")
        assert woken == [planning.conversation_id]
        [arrived] = post.letters.waiting(writer)
        assert arrived.destination == address
        opened = False
        now += 60
        post.maintain()
        eventually(lambda: len(woken) >= 3, "both open receiving sessions to be woken")
        assert sorted(woken[1:]) == sorted([older.conversation_id, peer.conversation_id])


def test_a_receipt_survives_clock_jumps_and_pruning_until_the_plan_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = NOW.timestamp()

    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        letter_id = plan(post)
        now = DUE.timestamp()
        with monkeypatch.context() as failure:
            hold_retirement(failure)
            post.maintain()
            [received] = post.letters.waiting(RECEIVER)
            post.letters.take(RECEIVER, received.letter_id)
            post.letters.finish(RECEIVER, received.letter_id)
            now += 10 * 86400
            post.maintain()
            assert pack(tmp_path, letter_id).exists()
            with pytest.raises(PostError, match="This planned letter is gone"):
                post.planned.delete(letter_id)
            with pytest.raises(PostError, match="This planned letter is gone"):
                post.planned.read(letter_id)
            with pytest.raises(PostError, match="Let the service finish"):
                check_store_format(tmp_path, {STORE_FORMAT + 1})
    with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: True, clock=lambda: now) as post:
        post.maintain()
        assert not pack(tmp_path, letter_id).exists()
        assert post.letters.waiting(RECEIVER) == []
        assert check_store_format(tmp_path, {STORE_FORMAT + 1}) is not None


@pytest.mark.integration
@pytest.mark.parametrize("checkpoint", ["plan-staged", "send-staged", "pack-published", "letter-inserted", "receipt-inserted", "committed", "retired", "removed"])
def test_a_crash_at_each_sending_step_recovers_once(tmp_path: Path, checkpoint: str) -> None:
    letter_id = None
    if checkpoint != "plan-staged":
        with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: True, clock=NOW.timestamp) as post:
            letter_id = plan(post, parts=[INVOICE])
    result = subprocess.run([sys.executable, __file__, str(tmp_path), checkpoint], capture_output=True, text=True, timeout=120, check=False)
    assert result.returncode == 71, result.stderr
    resumed = DUE + timedelta(days=10)
    with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: True, clock=resumed.timestamp) as post:
        post.maintain()
        assert list((tmp_path / ".legion" / "service" / "planned").iterdir()) == []
        if letter_id is None:
            assert post.letters.waiting(RECEIVER) == []
            return
        post.maintain()
        [arrived] = post.letters.waiting(RECEIVER)
        assert arrived.message_id == letter_id
        with post.letters.attachment(RECEIVER, arrived.letter_id, INVOICE.part_id).stream as source:
            assert source.read() == DATA


def _crash_during_send(home: Path, checkpoint: str) -> None:
    move = _files.move
    connect = sqlite3.connect

    def move_and_crash(source: Path, destination: Path, **options: bool) -> Path:
        if destination.parent.name == "post" and checkpoint == "send-staged":
            os._exit(71)
        moved = move(source, destination, **options)
        if (destination.parent.name == "post" and checkpoint == "pack-published") or (destination.name.startswith("retired-") and checkpoint == "retired"):
            os._exit(71)
        return moved

    def connect_and_crash(database: str, *, uri: bool, timeout: float) -> sqlite3.Connection:
        db = connect(database, uri=uri, timeout=timeout)
        receipt_written = False

        def crash_before_commit(sql: str) -> None:
            nonlocal receipt_written
            if sql.startswith("INSERT INTO receipts"):
                if checkpoint == "letter-inserted":
                    os._exit(71)
                receipt_written = True
            if sql == "COMMIT" and receipt_written and checkpoint == "receipt-inserted":
                os._exit(71)

        db.set_trace_callback(crash_before_commit)
        return db

    def wake(*_args: object) -> bool:
        if checkpoint == "committed":
            os._exit(71)
        return False

    with post_services(home, session_exists=lambda _: False, known=lambda _: True, clock=NOW.timestamp if checkpoint == "plan-staged" else DUE.timestamp, planned_notice=wake) as post:
        if checkpoint == "plan-staged":
            with post.planned.plan(WRITER, DESTINATION, DUE, Manifest(text="Pay the invoice", parts=[INVOICE])) as upload:
                upload.start(INVOICE.part_id)
                upload.write(DATA)
                upload.end()
                os._exit(71)
        with patch.object(_files, "move", move_and_crash), patch.object(sqlite3, "connect", connect_and_crash):
            post.maintain()
        if checkpoint == "removed":
            os._exit(71)


if __name__ == "__main__":
    _crash_during_send(Path(sys.argv[1]), sys.argv[2])
