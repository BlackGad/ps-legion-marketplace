import asyncio
import io
import json
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, suppress
from datetime import datetime
from functools import partial
from pathlib import Path
from threading import Timer
from time import time
from typing import cast
from unittest.mock import Mock

import pytest
import test_post_door
from cli_runner import terminal
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.cli._finished_letters_option import FinishedLettersOption
from legion.cli._inbox_page import InboxPage
from legion.cli._options_page import OptionsPage
from legion.cli._page_builders import start_page
from legion.core._home import settings_path
from legion.core._launch_record import LAUNCH_ID
from legion.host._door import make_app
from legion.host._post_client import PostClient
from legion.host._post_door import PostDoor
from legion.host._post_notices import PostNotices
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp.server import call
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import OutsideMessage, Topic
from legion.services.post.letters import (
    Inbox,
    InboxChanged,
    InboxListing,
    InboxRequest,
    InboxSelection,
    Mailbox,
    Manifest,
    PostError,
    PostServices,
    Reader,
)
from legion.services.stores import Stores
from missing_safe import MissingSafe
from post_fixtures import caller, mailbox, open_test_post, set_test_topic
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from test_post import send
from test_post_topics import Clock, TestChannel, add_channel
from waiting import eventually

ESC = "\x1b"
UP = "\x1b[A"
BACKSPACE = "\x7f"
DAY = 86400

client = test_post_door.client
state = test_post_door.state
_READER = Reader("keeper", "keeper-session", "keeper-chat")
_SENDER = Reader("sender", "sender-session", "sender-chat")


@pytest.fixture
def clock() -> Clock:
    clock = Clock()
    clock.now = time()
    return clock


@pytest.fixture
def app(tmp_path: Path, state: ServiceState, clock: Clock) -> Iterator[FastAPI]:
    stores = Stores(tmp_path)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as mail, PostDoor.open(stores, lambda: nullcontext(mail), notices=PostNotices(stores.sessions, lambda *_: False)) as door:
        app = make_app(state, lambda: None, door, safe=MissingSafe())
        app.state.mail = mail
        yield app


@pytest.fixture
def owner(tmp_path: Path, client: TestClient, state: ServiceState) -> Iterator[PostClient]:
    folder = ServiceFolder(tmp_path)
    folder.publish(state)
    with folder.acquire():
        yield PostClient(client, tmp_path)


def choose_days(home: Path, days: int) -> None:
    settings_path(home).parent.mkdir(parents=True, exist_ok=True)
    settings_path(home).write_text(json.dumps({"schemaVersion": 1, "agents": [], "channels": [], "finished_letter_days": days}), encoding="utf-8")


def saved_days(home: Path) -> object:
    return json.loads(settings_path(home).read_text(encoding="utf-8")).get("finished_letter_days")


def finished(post: PostServices, clock: Clock, message_id: str, *, days_ago: float = 0, text: str = "Work") -> str:
    now = clock.now
    clock.now = now - days_ago * DAY
    letter_id = send(post, message_id, sender=_SENDER, destination=Mailbox(guardian="keeper"), manifest=Manifest(text=text))
    post.letters.take(_READER, letter_id)
    post.letters.finish(_READER, letter_id)
    clock.now = now
    return letter_id


def options(owner: PostClient) -> OptionsPage:
    return OptionsPage([FinishedLettersOption(owner.home, owner, color=False)], color=False)


def change(monkeypatch: pytest.MonkeyPatch, owner: PostClient, keys: str) -> str:
    with terminal(monkeypatch, "\r" + keys + ESC, rows=30) as screen:
        options(owner).show()
    return screen.getvalue()


def test_options_page_shows_the_default_and_escape_changes_nothing(monkeypatch: pytest.MonkeyPatch, owner: PostClient) -> None:
    output = change(monkeypatch, owner, ESC)
    assert "Keep finished letters" in output
    assert "3 days" in output
    assert "How long Inbox keeps them." in output
    assert not settings_path(owner.home).exists()


@pytest.mark.parametrize(("keys", "days"), [(BACKSPACE + "10\r", 10), (BACKSPACE + "1\r", 1)])
def test_a_change_that_deletes_nothing_is_saved_without_a_question(monkeypatch: pytest.MonkeyPatch, app: FastAPI, owner: PostClient, clock: Clock, keys: str, days: int) -> None:
    finished(app.state.mail, clock, "today")
    output = change(monkeypatch, owner, keys)
    assert "Type yes" not in output
    assert saved_days(owner.home) == days
    assert f"{days} {'day' if days == 1 else 'days'}" in output


@pytest.mark.parametrize("value", ["0", "366", "2.5", "many", ""])
def test_a_wrong_value_is_explained_and_asked_again(monkeypatch: pytest.MonkeyPatch, owner: PostClient, value: str) -> None:
    output = change(monkeypatch, owner, BACKSPACE + value + "\r" + ESC)
    assert "Type a whole number of days from 1 to 365." in output
    assert not settings_path(owner.home).exists()


@pytest.mark.parametrize(("answer", "saved"), [("yes", 1), ("no", None)])
def test_fewer_days_with_letters_that_go_ask_first(monkeypatch: pytest.MonkeyPatch, app: FastAPI, owner: PostClient, clock: Clock, answer: str, saved: int | None) -> None:
    post: PostServices = app.state.mail
    old = [finished(post, clock, name, days_ago=2) for name in ("one", "two")]
    recent = finished(post, clock, "recent")

    output = change(monkeypatch, owner, BACKSPACE + "1\r" + answer + "\r")

    assert "Keep finished letters for 1 day?" in output
    assert "2 letters, 8 B" in output
    assert "Letters finished more than 1 day ago are deleted now." in output
    assert (saved_days(owner.home) if settings_path(owner.home).exists() else None) == saved
    remaining = {row.letter_id for row in post.inbox.envelopes(finished=True)}
    assert remaining == ({recent} if saved else {recent, *old})


def test_fewer_days_save_nothing_while_the_letters_cannot_be_counted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output = change(monkeypatch, PostClient(Mock(), tmp_path), BACKSPACE + "1\r")
    assert "Nothing was changed." in output
    assert not settings_path(tmp_path).exists()


def test_a_changed_value_counts_while_the_service_runs(app: FastAPI, owner: PostClient, clock: Clock) -> None:
    post: PostServices = app.state.mail
    letter_id = finished(post, clock, "one", days_ago=2)
    choose_days(owner.home, 30)
    clock.now += 5 * DAY
    post.maintain()
    assert post.inbox.letter(letter_id)

    settings_path(owner.home).write_text("{", encoding="utf-8")
    clock.now += 400 * DAY
    post.maintain()
    assert post.inbox.letter(letter_id)

    choose_days(owner.home, 1)
    with pytest.raises(PostError, match="Letter not found"):
        post.inbox.letter(letter_id)
    post.maintain()
    assert not post.inbox.envelopes(finished=True)
    assert not (owner.home / f".legion/service/post/pack-{letter_id}").exists()


def resend(post: PostServices, message_id: str, text: str = "Work", to: str = "keeper") -> str:
    return send(post, message_id, sender=_SENDER, destination=Mailbox(guardian=to), manifest=Manifest(text=text))


@pytest.mark.parametrize("days", [1, 3, 30])
def test_a_repeat_is_recognised_for_three_days_from_arrival(tmp_path: Path, clock: Clock, days: int) -> None:
    choose_days(tmp_path, days)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        finished_id = finished(post, clock, "finished")
        deleted_id = finished(post, clock, "deleted")
        row = next(row for row in post.inbox.envelopes(finished=True) if row.letter_id == deleted_id)
        assert post.inbox.change(InboxSelection(letter_id=deleted_id, revision=row.revision), "delete")
        waiting_id = resend(post, "waiting")
        clock.now += 2 * DAY
        post.maintain()
        for message_id, letter_id in (("finished", finished_id), ("deleted", deleted_id), ("waiting", waiting_id)):
            assert resend(post, message_id) == letter_id
            with pytest.raises(PostError, match="different letter"):
                resend(post, message_id, "Other work")
            with pytest.raises(PostError, match="different letter"):
                resend(post, message_id, to="other")
        clock.now += 2 * DAY
        fresh = {message_id: resend(post, message_id, "Other work") for message_id in ("finished", "deleted", "waiting")}
        assert not {*fresh.values()} & {finished_id, deleted_id, waiting_id}


def test_a_reused_message_id_leaves_the_earlier_letter_as_it_was(tmp_path: Path, clock: Clock) -> None:
    choose_days(tmp_path, 30)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        first = finished(post, clock, "report")
        # Any printable message ID is valid, also one that looks like a letter ID.
        finished(post, clock, first)
        clock.now += 4 * DAY
        second = resend(post, "report", "New work")
        assert second != first
        assert post.inbox.letter(first).envelope.message_id == "report"
        assert post.inbox.letter(second).envelope.message_id == "report"


@pytest.mark.parametrize("days", [1, 30])
def test_a_channel_repeat_is_recognised_for_three_days_from_arrival(tmp_path: Path, clock: Clock, days: int) -> None:
    choose_days(tmp_path, days)
    reader = Reader("river", "river-session", "river-chat")
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="talk", name="Talk", purpose="talk", guardians=frozenset({"river"})))
        channel = TestChannel(post, "example")
        message = OutsideMessage(id="one", topic="talk", writer="owner", place="paired", written_at=clock.now)
        receipt = channel.bring(message)
        unread = channel.bring(message.model_copy(update={"id": "lost", "topic": "missing"}))
        assert receipt.letter_id
        post.letters.take(reader, receipt.letter_id)
        post.letters.finish(reader, receipt.letter_id)
        clock.now += 2 * DAY
        post.maintain()
        assert channel.bring(message) == receipt
        assert channel.bring(message.model_copy(update={"id": "lost", "topic": "missing"})) == unread
        with pytest.raises(PostError, match="different"):
            channel.bring(message, Manifest(text="Other"))
        clock.now += 2 * DAY
        again = channel.bring(message.model_copy(update={"written_at": clock.now}))
        assert again.status == "accepted"
        assert again.letter_id != receipt.letter_id


def packs(home: Path) -> list[Path]:
    return list((home / ".legion/service/post").glob("pack-*"))


def test_a_missing_settings_file_deletes_nothing(tmp_path: Path, clock: Clock) -> None:
    choose_days(tmp_path, 30)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        letter_id = finished(post, clock, "one", days_ago=10)
        settings_path(tmp_path).unlink()
        post.maintain()
        assert post.inbox.letter(letter_id)
        # A file without the field means 3 days.
        settings_path(tmp_path).write_text('{"schemaVersion":1,"agents":[],"channels":[]}', encoding="utf-8")
        with pytest.raises(PostError, match="Letter not found"):
            post.inbox.letter(letter_id)
        post.maintain()
        assert not packs(tmp_path)


def test_reading_never_cleans(tmp_path: Path, clock: Clock) -> None:
    choose_days(tmp_path, 1)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        finished(post, clock, "old", days_ago=2)
        waiting_id = resend(post, "waiting")
        post.letters.waiting(_READER)
        post.letters.mail_groups(_READER, None)
        post.letters.fetch(_READER, waiting_id)
        post.letters.take(_READER, waiting_id)
        post.inbox.envelopes(finished=True)
        assert len(packs(tmp_path)) == 2
        post.maintain()
        assert [pack.name for pack in packs(tmp_path)] == [f"pack-{waiting_id}"]


def test_a_number_saved_while_a_pass_waits_counts(tmp_path: Path, clock: Clock) -> None:
    choose_days(tmp_path, 1)
    block = False
    timers: list[Timer] = []

    # Post calls this between the two writes of a maintenance pass.
    def hold_the_database(_channel: str) -> None:
        nonlocal block
        if not block:
            return
        block = False
        db = sqlite3.connect(tmp_path / ".legion/service/post/index.sqlite3", check_same_thread=False)
        db.execute("BEGIN IMMEDIATE")

        def save_and_release() -> None:
            choose_days(tmp_path, 30)
            db.commit()
            db.close()

        # wait-ok: the pass has to be waiting for the database when the number changes
        timers.append(Timer(0.5, save_and_release))
        timers[0].start()

    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock, entries_ready=hold_the_database) as post:
        letter_id = finished(post, clock, "one", days_ago=2)
        add_channel(post, "example")
        set_test_topic(post, "example", Topic(id="one", name="One", purpose="follow"))
        block = True
        post.maintain()
        timers[0].join()
        assert post.inbox.letter(letter_id)


def shown(screen: io.StringIO, choice: str) -> bool:
    return choice in screen.getvalue().partition("Show / Days")[2]


@pytest.mark.parametrize(
    ("days", "choices"),
    [
        (1, ["last day", "today"]),
        (3, ["last 3 days", "today", "last 2 days"]),
        (30, ["last 30 days", "today", "last 3 days", "last 7 days"]),
    ],
)
@pytest.mark.usefixtures("app")
@pytest.mark.usefixtures("app")
def test_the_days_filter_follows_the_option(monkeypatch: pytest.MonkeyPatch, owner: PostClient, days: int, choices: list[str]) -> None:
    choose_days(owner.home, days)
    page = InboxPage(owner, GuardianStore(owner.home), Mock(), Mock(), color=False)
    with terminal(monkeypatch, None, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def look_at_the_choices() -> None:
            try:
                eventually(lambda: "No finished letters match." in screen.getvalue(), "Finished letters", timeout=5)
                pipe.send_text("\r")
                for choice in choices:
                    eventually(partial(shown, screen, choice), choice, timeout=5)
            finally:
                # Ctrl-C closes whatever page is open.
                pipe.send_text("\x03")

        checking = driver.submit(look_at_the_choices)
        with suppress(KeyboardInterrupt):
            page.show(InboxRequest(action="finished"))
        checking.result()
    listed = screen.getvalue().partition("Show / Days")[2]
    positions = [listed.index(choice) for choice in choices]
    assert positions == sorted(positions)


@pytest.mark.usefixtures("app")
def test_inbox_names_the_chosen_time(monkeypatch: pytest.MonkeyPatch, owner: PostClient) -> None:
    choose_days(owner.home, 30)
    with terminal(monkeypatch, ESC, rows=30) as screen:
        InboxPage(owner, GuardianStore(owner.home), Mock(), Mock(), color=False).show()
    assert "last 30 days" in screen.getvalue()


@pytest.mark.parametrize(("days", "expected"), [(None, 3), (30, 3), (7, 2), (1, 1)])
def test_guardian_inbox_accepts_any_number_of_days(monkeypatch: pytest.MonkeyPatch, app: FastAPI, owner: PostClient, clock: Clock, days: int | None, expected: int) -> None:
    choose_days(owner.home, 30)
    post: PostServices = app.state.mail
    for name, age in (("today", 0), ("week", 5), ("month", 20)):
        finished(post, clock, name, days_ago=age)
    launch = caller(owner.home, mailbox(owner.home, "repo"))
    monkeypatch.setenv(LAUNCH_ID, launch.launch_id)
    monkeypatch.setattr("legion.mcp._inbox_tools.post_http", lambda _timeout: TestClient(app, base_url="http://127.0.0.1:9090"))
    arguments = {"action": "finished"} | ({} if days is None else {"days": days})
    reply = asyncio.run(call(owner.home, "inbox_owner", lambda _: arguments))
    assert reply.ok, reply.error
    assert isinstance(reply.data, dict)
    assert reply.data["total"] == expected


def test_a_number_saved_by_another_window_is_what_the_entry_is_compared_with(monkeypatch: pytest.MonkeyPatch, app: FastAPI, owner: PostClient, clock: Clock) -> None:
    post: PostServices = app.state.mail
    choose_days(owner.home, 3)
    with terminal(monkeypatch, None, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def walk() -> None:
            try:
                pipe.send_text("\r")
                eventually(lambda: "Days, from 1 to 365" in screen.getvalue(), "number prompt", timeout=5)
                choose_days(owner.home, 30)
                finished(post, clock, "one", days_ago=8)
                pipe.send_text(BACKSPACE + "7\r")
                eventually(lambda: "Type yes" in screen.getvalue(), "question", timeout=5)
                pipe.send_text("no\r")
            finally:
                pipe.send_text("\x03")

        checking = driver.submit(walk)
        with suppress(KeyboardInterrupt):
            options(owner).show()
        checking.result()
    assert "1 letter, 4 B" in screen.getvalue()
    assert saved_days(owner.home) == 30


@pytest.mark.parametrize(("typed", "days"), [(" 003 ", 3), ("9" * 5000, None)])
def test_a_long_or_padded_entry_is_read_or_explained(monkeypatch: pytest.MonkeyPatch, owner: PostClient, typed: str, days: int | None) -> None:
    choose_days(owner.home, 2)
    output = change(monkeypatch, owner, BACKSPACE + typed + "\r" + ("" if days else ESC))
    assert saved_days(owner.home) == (days or 2)
    assert ("Type a whole number of days from 1 to 365." in output) == (days is None)


def test_the_hint_fits_a_narrow_window_and_escape_leaves_the_question(monkeypatch: pytest.MonkeyPatch, app: FastAPI, owner: PostClient, clock: Clock) -> None:
    choose_days(owner.home, 3)
    finished(app.state.mail, clock, "one", days_ago=2)
    with terminal(monkeypatch, "\r" + BACKSPACE + "1\r" + ESC + ESC, columns=30, rows=30) as screen:
        options(owner).show()
    assert "How long Inbox keeps them." in screen.getvalue()
    assert saved_days(owner.home) == 3


@pytest.mark.parametrize(("days", "expected"), [(None, 2), (1, 1)])
def test_with_one_day_today_is_narrower_than_the_last_day(app: FastAPI, owner: PostClient, clock: Clock, days: int | None, expected: int) -> None:
    choose_days(owner.home, 1)
    # Noon, so that 18 hours ago is yesterday.
    clock.now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    post: PostServices = app.state.mail
    finished(post, clock, "yesterday", days_ago=18 / 24)
    finished(post, clock, "today")
    listing = Inbox(post.inbox, post.queue, lambda _: True, lambda _: None, clock).list(InboxRequest(action="finished", days=days))
    assert len(listing.letters) == expected


def test_many_letters_are_deleted_in_parts(tmp_path: Path, clock: Clock) -> None:
    choose_days(tmp_path, 3)
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        for number in range(250):
            finished(post, clock, f"m{number}", days_ago=2)
        choose_days(tmp_path, 1)
        post.maintain()
        assert 0 < len(packs(tmp_path)) < 250
        assert not post.inbox.envelopes(finished=True)
        eventually(lambda: post.maintain() or not packs(tmp_path), "all files removed", timeout=30)


def test_start_page_opens_options(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with terminal(monkeypatch, None, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def walk() -> None:
            try:
                eventually(lambda: "Options" in screen.getvalue(), "start page", timeout=5)
                pipe.send_text(UP * 2 + "\r")
                eventually(lambda: "Keep finished letters" in screen.getvalue(), "Options page", timeout=5)
            finally:
                pipe.send_text(ESC)
                pipe.send_text(ESC + "\r")

        checking = driver.submit(walk)
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda *_: 0).show() == 0
        checking.result()


def test_delete_all_takes_only_the_letters_that_the_page_counted(owner: PostClient, app: FastAPI, clock: Clock) -> None:
    post: PostServices = app.state.mail
    choose_days(owner.home, 1)
    recent = finished(post, clock, "recent")
    older = finished(post, clock, "older", days_ago=2)
    page = owner.inbox(InboxRequest(action="finished"), InboxListing)
    assert [row.letter_id for row in page.letters] == [recent]
    choose_days(owner.home, 30)
    [row] = page.letters
    assert owner.inbox(InboxRequest(action="delete_finished", oldest=row.done_at, read_at=page.read_at), InboxChanged).changed
    assert [row.letter_id for row in owner.inbox(InboxRequest(action="finished"), InboxListing).letters] == [older]
