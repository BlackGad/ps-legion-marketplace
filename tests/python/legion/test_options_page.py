import asyncio
import io
import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import partial
from pathlib import Path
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
from legion.cli._start_page import start_page
from legion.core._home import settings_path
from legion.core._launch_record import LAUNCH_ID
from legion.host._door import make_app
from legion.host._post_client import PostClient
from legion.host._post_door import PostDoor
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp.server import call
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post import (
    Mailbox,
    MailStore,
    Manifest,
    PostError,
    Reader,
)
from legion.services.post._inbox_models import InboxRequest
from legion.services.stores import Stores
from post_fixtures import caller, mailbox
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from test_post import send
from test_post_topics import Clock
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
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as mail, PostDoor.open(Stores(tmp_path), lambda: mail) as door:
        app = make_app(state, lambda: None, door)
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


def finished(post: MailStore, clock: Clock, message_id: str, *, days_ago: float = 0, text: str = "Work") -> str:
    now = clock.now
    clock.now = now - days_ago * DAY
    letter_id = send(post, message_id, sender=_SENDER, destination=Mailbox(guardian="keeper"), manifest=Manifest(text=text))
    post.take(_READER, letter_id)
    post.finish(_READER, letter_id)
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
    assert "How long you can read them in the Inbox." in output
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
    post: MailStore = app.state.mail
    old = [finished(post, clock, name, days_ago=2) for name in ("one", "two")]
    recent = finished(post, clock, "recent")

    output = change(monkeypatch, owner, BACKSPACE + "1\r" + answer + "\r")

    assert "Keep finished letters for 1 day?" in output
    assert "2 letters, 8 B" in output
    assert "Letters finished more than 1 day ago are deleted now." in output
    assert (saved_days(owner.home) if settings_path(owner.home).exists() else None) == saved
    remaining = {row.letter_id for row in post.inbox_envelopes(finished=True)}
    assert remaining == ({recent} if saved else {recent, *old})


def test_fewer_days_save_nothing_while_the_letters_cannot_be_counted(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output = change(monkeypatch, PostClient(Mock(), tmp_path), BACKSPACE + "1\r")
    assert "Nothing was changed." in output
    assert not settings_path(tmp_path).exists()


def test_a_changed_value_counts_while_the_service_runs(app: FastAPI, owner: PostClient, clock: Clock) -> None:
    post: MailStore = app.state.mail
    letter_id = finished(post, clock, "one", days_ago=2)
    choose_days(owner.home, 30)
    clock.now += 5 * DAY
    post.maintain()
    assert post.inbox_letter(letter_id)

    settings_path(owner.home).write_text("{", encoding="utf-8")
    clock.now += 400 * DAY
    post.maintain()
    assert post.inbox_letter(letter_id)

    choose_days(owner.home, 1)
    with pytest.raises(PostError, match="Letter not found"):
        post.inbox_letter(letter_id)
    post.maintain()
    assert not post.inbox_envelopes(finished=True)
    assert not (owner.home / f".legion/service/post/pack-{letter_id}").exists()


@pytest.mark.parametrize("days", [1, 3, 30])
def test_a_repeat_is_recognised_for_three_days_whatever_is_chosen(tmp_path: Path, clock: Clock, days: int) -> None:
    choose_days(tmp_path, days)
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        letter_id = finished(post, clock, "one")
        clock.now += 2 * DAY
        post.maintain()
        assert send(post, "one", sender=_SENDER, destination=Mailbox(guardian="keeper"), manifest=Manifest(text="Work")) == letter_id
        clock.now += 2 * DAY
        post.maintain()
        fresh = send(post, "one", sender=_SENDER, destination=Mailbox(guardian="keeper"), manifest=Manifest(text="Work"))
        assert fresh != letter_id
        kept = [row.letter_id for row in post.inbox_envelopes(finished=True)]
        assert kept == ([letter_id] if days == 30 else [])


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
    post: MailStore = app.state.mail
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


def test_many_letters_are_deleted_in_parts(tmp_path: Path, clock: Clock) -> None:
    with MailStore(tmp_path, session_exists=lambda _: True, clock=clock) as post:
        for number in range(520):
            finished(post, clock, f"m{number}", days_ago=2)
        choose_days(tmp_path, 1)
        folder = tmp_path / ".legion/service/post"
        post.maintain()
        assert len(list(folder.glob("pack-*"))) == 20
        assert not post.inbox_envelopes(finished=True)
        post.maintain()
        assert not list(folder.glob("pack-*"))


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
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda *_: 0) == 0
        checking.result()
