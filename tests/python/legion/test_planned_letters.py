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
from unittest.mock import patch

import pytest

from legion.core import _files
from legion.core._launch_record import GuardianLaunch
from legion.core._launch_writer import publish_launch
from legion.host._post_notices import PostNotices
from legion.services.post.letters import (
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
    move = _files.move

    def held(source: Path, destination: Path, **options: bool) -> Path:
        if destination.name.startswith("retired-"):
            raise PermissionError(errno.EACCES, "file held open", source)
        return move(source, destination, **options)

    with post_services(tmp_path, session_exists=lambda _: False, known=lambda _: known, clock=lambda: now) as post:
        cancelled = plan(post, message_id="cancelled", parts=[INVOICE])
        still_due = plan(post)
        with monkeypatch.context() as failure:
            failure.setattr(_files, "move", held)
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
    move = _files.move

    def held(source: Path, destination: Path, **options: bool) -> Path:
        if destination.name.startswith("retired-"):
            raise PermissionError(errno.EACCES, "file held open", source)
        return move(source, destination, **options)

    with post_services(tmp_path, session_exists=lambda _: True, known=lambda _: True, clock=lambda: now) as post:
        letter_id = plan(post)
        now = DUE.timestamp()
        with monkeypatch.context() as failure:
            failure.setattr(_files, "move", held)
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
