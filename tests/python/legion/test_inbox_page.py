import asyncio
import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from unittest.mock import Mock

import httpx
import pytest
import test_post_door
from cli_runner import run, terminal
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.cli._inbox_files import InboxFiles
from legion.cli._inbox_page import InboxPage
from legion.cli._page_builders import start_page
from legion.core._launch_record import LAUNCH_ID
from legion.host._post_client import PostClient
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp.server import call
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import OutsideMessage, Topic
from legion.services.post.letters import (
    InboxListing,
    InboxReason,
    InboxRequest,
    InboxRow,
    Mailbox,
    Manifest,
    Part,
    PostError,
    PostServices,
    Reader,
)
from legion.services.stores import Stores
from post_fixtures import caller, mailbox, set_test_topic
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from test_post import part, send
from test_post_topics import TestChannel, add_channel
from waiting import eventually

ESC = "\x1b"
UP = "\x1b[A"
DOWN = "\x1b[B"

app = test_post_door.app
client = test_post_door.client
notices = test_post_door.notices
state = test_post_door.state


@pytest.fixture
def owner(tmp_path: Path, client: TestClient, state: ServiceState) -> Iterator[PostClient]:
    folder = ServiceFolder(tmp_path)
    folder.publish(state)
    with folder.acquire():
        yield PostClient(client, tmp_path)


@pytest.fixture
def launch_file() -> Mock:
    return Mock(return_value=0)


@pytest.fixture
def inbox(owner: PostClient, launch_file: Mock) -> InboxPage:
    files = InboxFiles(owner, owner.home / ".legion/temp/inbox-files", launch_file, color=False)
    return InboxPage(owner, GuardianStore(owner.home), files, Mock(), color=False)


@pytest.mark.parametrize("width", [40, 80])
def test_inbox_renders_attention_and_escape_does_not_change_a_letter(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, width: int) -> None:
    client = Mock(spec=PostClient)
    row = InboxRow(
        letter_id="a" * 32,
        revision="0" * 16,
        source=Mailbox(guardian="river"),
        destination=Mailbox(guardian="moss"),
        state="new",
        first_line="Check \x1b]52;terminal behavior " + "a" * 100,
        saved_at=datetime.now(UTC).timestamp(),
        taken_guardian=None,
        taken_at=None,
        done_at=None,
        note=None,
        reason="moss is deleted",
        attention=InboxReason(kind="deleted", detail="moss"),
    )
    client.inbox.return_value = InboxListing(letters=[row], total=1, other_count=2)
    page = InboxPage(client, GuardianStore(tmp_path), Mock(spec=InboxFiles), Mock(), color=False)

    with terminal(monkeypatch, ESC, columns=width, rows=32) as screen:
        page.show()

    output = screen.getvalue()
    assert "Moss is deleted" in output
    assert "2 more are waiting or in work" in output
    assert "\x1b]52;terminal" not in output
    assert "\\x1b]52;terminal" in output
    if width == 80:
        assert "…" in output
        assert "From" in output
        assert "Age" in output
    assert client.inbox.call_count == 1


def test_give_is_first_even_on_a_long_letter_and_shows_the_name(monkeypatch: pytest.MonkeyPatch, app: FastAPI, inbox: InboxPage) -> None:
    inbox.guardians.create_guardian(Guardian("stone", "The Stone Guardian", ["Review work"]), "# Stone")
    post: PostServices = app.state.mail
    letter_id = send(post, manifest=Manifest(text="A long letter\n" + "Lots of details\n" * 40 + "BOTTOM"))
    with terminal(monkeypatch, None, rows=16) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def give_after_reading() -> None:
            try:
                eventually(lambda: "A long letter" in screen.getvalue(), "Inbox list", timeout=5)
                pipe.send_text("\r")
                eventually(lambda: "Give it to a Guardian" in screen.getvalue(), "letter actions", timeout=5)
                pipe.send_text("\x1b[6~" * 12)
                eventually(lambda: "BOTTOM" in screen.getvalue(), "last line of letter", timeout=5)
                pipe.send_text("\r\r")
                eventually(lambda: "Given to The Stone Guardian" in screen.getvalue(), "give result", timeout=5)
            finally:
                pipe.send_text(ESC * 3)

        checking = driver.submit(give_after_reading)
        inbox.show()
        checking.result()
    assert "Given to The Stone Guardian" in screen.getvalue()
    assert post.inbox.letter(letter_id).envelope.destination.guardian == "stone"


def test_put_back_shows_result(monkeypatch: pytest.MonkeyPatch, app: FastAPI, inbox: InboxPage) -> None:
    post: PostServices = app.state.mail
    letter_id = send(post)
    session = Stores(inbox.client.home).sessions.create_session("keeper", "codex", "fixture-account", inbox.client.home)
    post.letters.take(Reader("keeper", session.id, session.conversations[0].id), letter_id)
    with terminal(monkeypatch, "\r" + DOWN + "\r" + ESC, rows=25) as screen:
        inbox.show(InboxRequest(action="all"))
    assert "Put back" in screen.getvalue()
    assert post.inbox.letter(letter_id).envelope.state == "new"


def test_delete_from_list_shows_result(monkeypatch: pytest.MonkeyPatch, app: FastAPI, inbox: InboxPage) -> None:
    post: PostServices = app.state.mail
    letter_id = send(post)
    session = Stores(inbox.client.home).sessions.create_session("keeper", "codex", "fixture-account", inbox.client.home)
    post.letters.take(Reader("keeper", session.id, session.conversations[0].id), letter_id)
    with terminal(monkeypatch, "xyes\r" + ESC, rows=25) as screen:
        inbox.show(InboxRequest(action="all"))
    assert "In work  Keeper" in screen.getvalue()
    assert "Deleted" in screen.getvalue()
    with pytest.raises(PostError, match="Letter not found"):
        post.inbox.letter(letter_id)


def test_delete_reports_who_took_the_letter_while_confirmation_was_open(
    monkeypatch: pytest.MonkeyPatch,
    app: FastAPI,
    inbox: InboxPage,
) -> None:
    post: PostServices = app.state.mail
    letter_id = send(post)
    session = Stores(inbox.client.home).sessions.create_session("keeper", "codex", "fixture-account", inbox.client.home)
    reader = Reader("keeper", session.id, session.conversations[0].id)
    with terminal(monkeypatch, None, rows=25) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def take_while_open() -> None:
            try:
                eventually(lambda: "New and taken" in screen.getvalue(), "Inbox opened")
                pipe.send_text("x")
                eventually(lambda: "Delete this letter?" in screen.getvalue(), "delete confirmation")
                post.letters.take(reader, letter_id)
                pipe.send_text("yes\r")
                eventually(lambda: "Keeper has taken this letter. Nothing was changed." in screen.getvalue(), "current state")
            finally:
                pipe.send_text(ESC)

        checking = driver.submit(take_while_open)
        inbox.show(InboxRequest(action="all"))
        checking.result()
    assert post.inbox.letter(letter_id).envelope.state == "taken"


def test_finished_filter_and_bulk_delete_include_hidden_letters(monkeypatch: pytest.MonkeyPatch, app: FastAPI, inbox: InboxPage) -> None:
    post: PostServices = app.state.mail
    for index in (1, 2):
        letter_id = send(post, f"m{index}", destination=Mailbox(guardian=f"keeper-{index}"), manifest=Manifest(text=f"Letter {index}"))
        name = f"keeper-{index}"
        session = Stores(inbox.client.home).sessions.create_session(name, "codex", "fixture-account", inbox.client.home)
        reader = Reader(name, session.id, session.conversations[0].id)
        post.letters.take(reader, letter_id)
        post.letters.finish(reader, letter_id, "Read")
    with terminal(monkeypatch, UP * 2 + "\r" + DOWN + "\r" + DOWN * 3 + "\ryes\r" + ESC, rows=32) as screen:
        inbox.show(InboxRequest(action="finished"))
    output = screen.getvalue()
    assert "Keeper 1" in output
    assert "This also deletes letters hidden by the filters." in output
    assert "Deleted the finished letters" in output
    assert not post.inbox.envelopes(finished=True)


def test_the_next_finished_letter_is_chosen_after_a_deletion(monkeypatch: pytest.MonkeyPatch, app: FastAPI, inbox: InboxPage) -> None:
    post: PostServices = app.state.mail
    session = Stores(inbox.client.home).sessions.create_session("keeper", "codex", "fixture-account", inbox.client.home)
    reader = Reader("keeper", session.id, session.conversations[0].id)
    for index in (1, 2):
        letter_id = send(post, f"m{index}", destination=Mailbox(guardian="keeper"))
        post.letters.take(reader, letter_id)
        post.letters.finish(reader, letter_id)
    with terminal(monkeypatch, "xyes\r" * 2 + ESC, rows=32):
        inbox.show(InboxRequest(action="finished"))
    assert not post.inbox.envelopes(finished=True)


@pytest.mark.parametrize(("name", "default"), [("plans/file.bin", "file.bin"), (".", "attachment"), ("..", "attachment")])
def test_save_prefills_full_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app: FastAPI, inbox: InboxPage, name: str, default: str) -> None:
    monkeypatch.chdir(tmp_path)
    post: PostServices = app.state.mail
    payload = b"Fixture"
    attachment = Part.model_validate(part(payload).model_dump() | {"display_name": name})
    assert attachment.file_name == default
    send(post, manifest=Manifest(text="Work", parts=[attachment]), chunks=[payload])
    keys = "\r" + DOWN + "\r\r\r" + ESC * 2
    with terminal(monkeypatch, keys, rows=26, columns=160) as screen:
        inbox.show()
    assert str(tmp_path / default) in screen.getvalue()
    assert "Saved" in screen.getvalue()
    assert (tmp_path / default).read_bytes() == payload


@pytest.mark.parametrize("hidden", [" " * 60, "x" * 3000])
def test_open_warns_for_each_file_and_clears_the_previous_copy(monkeypatch: pytest.MonkeyPatch, app: FastAPI, inbox: InboxPage, launch_file: Mock, hidden: str) -> None:
    post: PostServices = app.state.mail
    payload = b"Fixture"
    attachment = part(payload).model_copy(update={"display_name": f"invoice.pdf{hidden}.exe"})
    send(post, manifest=Manifest(text="Work", parts=[attachment]), chunks=[payload])
    open_file = "\r" + DOWN + "\r" + DOWN + "\r"
    with terminal(monkeypatch, open_file + ESC * 3, rows=25) as screen:
        inbox.show()
    assert ".exe" in screen.getvalue().partition("Open this file?")[2]
    assert "Opening a file can run a program" in screen.getvalue()
    launch_file.assert_not_called()

    with terminal(monkeypatch, open_file + "yes\r" + ESC * 2, rows=25):
        inbox.show()
    launch_file.assert_called_once()
    first = Path(launch_file.call_args.args[0])
    assert first.suffix == ".exe"
    assert first.read_bytes() == payload

    with terminal(monkeypatch, open_file + "yes\r" + ESC * 2, rows=25):
        inbox.show()
    second = Path(launch_file.call_args.args[0])
    assert second.parent == first.parent
    assert second.read_bytes() == payload
    assert not first.exists()


def test_inbox_shows_post_refusal_and_only_offers_start_when_stopped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, state: ServiceState) -> None:
    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"code": "unavailable", "detail": "Post storage is unavailable"})

    folder = ServiceFolder(tmp_path)
    folder.publish(state)
    start = Mock()
    with httpx.Client(transport=httpx.MockTransport(refuse)) as http:
        page = InboxPage(PostClient(http, tmp_path), GuardianStore(tmp_path), Mock(spec=InboxFiles), start, color=False)
        with folder.acquire(), terminal(monkeypatch, ESC, rows=24) as screen:
            page.show()
        assert "Post storage is unavailable" in screen.getvalue()
        assert "Start the Legion service" not in screen.getvalue()

        with terminal(monkeypatch, ESC, rows=24) as screen:
            page.show()
        assert "Start the Legion service" in screen.getvalue()
    start.assert_not_called()


def test_stopped_inbox_explains_login_registration_before_starting(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    client = PostClient(Mock(), tmp_path)
    start = Mock()
    page = InboxPage(client, GuardianStore(tmp_path), Mock(spec=InboxFiles), start, color=False)
    with terminal(monkeypatch, "\r" + ESC * 2, rows=24) as screen:
        page.show()
    assert "Register this copy of Legion to start now and at login?" in screen.getvalue()
    start.assert_not_called()
    with terminal(monkeypatch, "\ryes\r" + ESC, rows=24):
        page.show()
    start.assert_called_once()


def test_start_loads_attention_count(monkeypatch: pytest.MonkeyPatch, app: FastAPI, owner: PostClient) -> None:
    post: PostServices = app.state.mail
    send(post)
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _timeout: TestClient(app))
    with terminal(monkeypatch, None, rows=24) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def exit_after_preview() -> None:
            try:
                eventually(lambda: "1 letter needs you" in screen.getvalue(), "Inbox preview", timeout=5)
            finally:
                pipe.send_text(UP + "\r")

        checking = driver.submit(exit_after_preview)
        assert start_page(Stores(owner.home), "legion", no_color=True, launch=lambda *_: 0).show() == 0
        checking.result()


def test_dashboard_json_reads_letter_text_through_the_inbox(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], app: FastAPI, owner: PostClient) -> None:
    post: PostServices = app.state.mail
    send(post, manifest=Manifest(text="First line\r\n" + "w" * 700))  # Its Guardian is gone, so it needs the owner.
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _timeout: TestClient(app))
    assert run(["--home", str(owner.home), "dashboard", "--json"]) == 0
    [letter] = json.loads(capsys.readouterr().out)["data"]["letters"]
    assert (letter["first_line"], letter["start"], letter["more"]) == ("First line", "First line\n" + "w" * 589, True)


@pytest.mark.parametrize("outside", [False, True])
def test_topic_letter_is_visible_on_pages_and_in_json(
    monkeypatch: pytest.MonkeyPatch,
    app: FastAPI,
    inbox: InboxPage,
    capsys: pytest.CaptureFixture[str],
    outside: bool,
) -> None:
    post: PostServices = app.state.mail
    add_channel(post, "example")
    repo = inbox.client.home / "project"
    repo.mkdir()
    topic = None if outside else "bug"
    set_test_topic(post, "example", Topic(id=topic, name="Bug reports", purpose="leave", repositories=frozenset({repo}), what_comes_in="Search problems"))
    channel = TestChannel(post, "example")
    channel.establish_topics()
    message = OutsideMessage(id="reports-1", topic=topic, writer="owner", place="paired", written_at=datetime.now(UTC).timestamp())
    if not outside:
        message = message.model_copy(update={"sender": "Site forms"})
    letter = channel.bring(message, Manifest(text="Search\tresults\u00a0are missing 👩\u200d💻."))
    assert letter.letter_id

    with terminal(monkeypatch, "\r" + ESC * 2, rows=28) as screen:
        inbox.show()
    output = screen.getvalue()
    if outside:
        assert "example, outside topics" in output
        assert "example · example" not in output
    else:
        assert "Site forms · Bug reports" in output
    assert "What comes in" in output
    assert "Search problems" in output
    assert "Search results are missing" in output
    assert "\\u200d" not in output

    monkeypatch.setattr("legion.host._post_client.post_http", lambda _timeout: TestClient(app))
    assert run(["--home", str(inbox.client.home), "inbox", "list", "--json"]) == 0
    [row] = json.loads(capsys.readouterr().out)["data"]["letters"]
    assert row["source"] is None
    assert row["source_name"] == ("example" if outside else "Site forms")
    assert row["topic_name"] == ("example, outside topics" if outside else "Bug reports")

    home = inbox.client.home
    launch = caller(home, mailbox(home, "test-repo"))
    monkeypatch.setenv(LAUNCH_ID, launch.launch_id)
    monkeypatch.setattr("legion.mcp._inbox_tools.post_http", lambda _timeout: TestClient(app))
    reply = asyncio.run(call(home, "inbox_owner", lambda _: {"action": "list"}))
    assert reply.ok
    assert isinstance(reply.data, dict)
    assert reply.data["letters"] == [row]
