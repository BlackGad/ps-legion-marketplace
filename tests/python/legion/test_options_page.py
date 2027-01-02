import asyncio
import io
import json
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from datetime import datetime
from functools import partial
from pathlib import Path
from threading import Timer
from time import time
from typing import cast
from unittest.mock import Mock

import pytest
import test_post_door
import vt_screen
from cli_runner import terminal
from conftest import REPO
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.cli._finished_letters_option import FinishedLettersOption
from legion.cli._inbox_page import InboxPage
from legion.cli._options_page import OptionsPage, Page
from legion.cli._page_builders import start_page
from legion.core import (
    _member_mode,
    _plugin,
    _service_contract,
    _validate,
)
from legion.core._home import settings_path
from legion.core._launch_record import LAUNCH_ID
from legion.core._validate import load_descriptors
from legion.host._commands import HostCommands
from legion.host._post_client import PostClient
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.mcp.server import call
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import OutsideMessage, Topic
from legion.services.post.letters import (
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
from post_fixtures import (
    caller,
    mailbox,
    open_test_app,
    open_test_post,
    set_test_topic,
)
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
    with open_test_post(tmp_path, session_exists=lambda _: True, clock=clock) as mail, open_test_app(state, lambda: None, stores, mail, safe=MissingSafe()) as app:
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
    settings_path(home).write_text(json.dumps({"schemaVersion": 1, "agents": [], "finished_letter_days": days}), encoding="utf-8")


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


def options(owner: PostClient, *, color: bool = False) -> OptionsPage:
    tools = load_descriptors()
    return OptionsPage(owner.home, tools, FinishedLettersOption(owner.home, owner, color=color), color=color)


def letters_options(owner: PostClient) -> OptionsPage:
    page = options(owner)
    page.selected = page.finished_letters.id
    return page


def change(monkeypatch: pytest.MonkeyPatch, owner: PostClient, keys: str) -> str:
    with terminal(monkeypatch, "\r" + keys + ESC, rows=30) as screen:
        letters_options(owner).show()
    return screen.getvalue()


DOWN = "\x1b[B"
RIGHTS = {"type": "string", "enum": ["safer", "full rights"], "default": "safer", "title": "Mode", "description": "What a member may do."}
MEMBER_RIGHTS = RIGHTS | {"enum": ["Full access", "Limited"], "default": "Full access"}
QUIET = {"type": "boolean", "default": False, "title": "Quiet", "description": "Says less."}


# One packaged tool with both roles: a choice for overseers, a choice and a switch for members.
@pytest.fixture
def quill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    skill = tmp_path / "packaged/skills/legion-fixture"
    shutil.copytree(REPO / "tests/fixtures/tools/legion-fixture", skill)
    (skill / "overseer.options.json").write_text(json.dumps({"properties": {"mode": RIGHTS}}), encoding="utf-8")
    (skill / "member.options.json").write_text(json.dumps({"properties": {"mode": MEMBER_RIGHTS, "quiet": QUIET}}), encoding="utf-8")
    monkeypatch.setattr(_plugin, "PLUGIN_ROOT", tmp_path / "packaged")
    monkeypatch.setattr(_validate, "PLUGIN_ROOT", tmp_path / "packaged")


def choose_options(home: Path, chosen: dict[str, object]) -> None:
    settings_path(home).parent.mkdir(parents=True, exist_ok=True)
    settings_path(home).write_text(json.dumps({"schemaVersion": 1, "agents": [], "tool_options": chosen}), encoding="utf-8")


def saved_options(home: Path) -> object:
    return json.loads(settings_path(home).read_text(encoding="utf-8")).get("tool_options")


def walk_options(monkeypatch: pytest.MonkeyPatch, home: Path, keys: str, *, color: bool = False) -> str:
    with terminal(monkeypatch, keys + ESC, rows=40, color=color) as screen:
        options(PostClient(Mock(), home), color=color).show()
    return screen.getvalue()


def test_options_sets_and_clears_the_service_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(HostCommands, "restart_port", Mock(return_value=_service_contract.MANUAL_RESTART))
    monkeypatch.setattr(Page, "watch", lambda _page, done, **_kwargs: done())
    page = options(PostClient(Mock(), tmp_path))
    page.selected = "service-port"
    with terminal(monkeypatch, "\r49152\r" + ESC, rows=40) as screen:
        page.show()
    assert "Automatic" in screen.getvalue()
    assert _service_contract.MANUAL_RESTART in screen.getvalue()
    assert "Guardian story" not in screen.getvalue()
    path = settings_path(tmp_path)
    assert json.loads(path.read_bytes())["service_port"] == 49152

    with terminal(monkeypatch, "\r" + BACKSPACE * 5 + "\r" + ESC, rows=40):
        page.show()
    assert "service_port" not in json.loads(path.read_bytes())


@pytest.mark.parametrize(
    ("typed", "message"),
    [
        ("1023", "Enter a port from 1024 to 65535, or leave it empty for automatic."),
        ("6000", "Choose a different port because browsers block this one."),
        ("6666", "Choose a different port because browsers block this one."),
        ("10080", "Choose a different port because browsers block this one."),
    ],
)
def test_options_refuses_an_invalid_service_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, typed: str, message: str) -> None:
    page = options(PostClient(Mock(), tmp_path))
    page.selected = "service-port"
    with terminal(monkeypatch, f"\r{typed}\r" + ESC + ESC, rows=40) as screen:
        page.show()
    assert message in screen.getvalue()
    assert not settings_path(tmp_path).exists()


@pytest.mark.parametrize(
    ("typed", "saved"),
    [
        ("  https://pc.example.net/dashboard  ", "https://pc.example.net"),
        ("http://pc.example.net:8080/", "http://pc.example.net:8080"),
        ("https://my-host.example.net:1", "https://my-host.example.net:1"),
        ("https://[2001:db8::1]:65535/dashboard", "https://[2001:db8::1]:65535"),
    ],
)
def test_options_sets_and_clears_the_dashboard_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, typed: str, saved: str) -> None:
    restart = Mock()
    monkeypatch.setattr(HostCommands, "restart_port", restart)
    page = options(PostClient(Mock(), tmp_path))
    page.selected = "service-port"
    with terminal(monkeypatch, DOWN + f"\r{typed}\r" + ESC, rows=40) as screen:
        page.show()
    assert "Address for other devices" in screen.getvalue()
    assert "Address saved." in screen.getvalue()
    path = settings_path(tmp_path)
    assert json.loads(path.read_bytes())["dashboard_address"] == saved

    with terminal(monkeypatch, "\r" + BACKSPACE * len(saved) + "\r" + ESC, rows=40) as screen:
        page.show()
    assert "Address cleared." in screen.getvalue()
    assert "dashboard_address" not in json.loads(path.read_bytes())
    restart.assert_not_called()


@pytest.mark.parametrize(("name", "title"), [("swagger", "Swagger"), ("redoc", "ReDoc")])
def test_options_turns_an_api_page_off_and_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, title: str) -> None:
    page = options(PostClient(Mock(), tmp_path))
    page.selected = name
    for value, shown in ((False, "Off"), (True, "On")):
        with terminal(monkeypatch, "\r" + ESC, rows=40) as screen:
            page.show()
        assert json.loads(settings_path(tmp_path).read_bytes())[name] is value
        [row] = [action for group in page.groups() for action in group.actions if action.id == name]
        assert [cell.text for cell in row.cells] == [shown]
        assert title in screen.getvalue()


@pytest.mark.parametrize(
    "typed",
    [
        "pc.example.net",
        "https://pc.example.net/dashboard?code=example",
        "https://pc.example.net/dashboard#example",
        "https://name@pc.example.net",
        "https://my_host_1",
        "https://.",
        "https://---",
        "https://-pc.example.net",
        "https://pc-.example.net",
        "https://pc..example.net",
        "https://[...]",
        "https://pc.example.net:0",
        "https://pc.example.net:65536",
        "https://pc.example.net/other",
    ],
)
def test_options_refuses_an_invalid_dashboard_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, typed: str) -> None:
    page = options(PostClient(Mock(), tmp_path))
    page.selected = "dashboard-address"
    with terminal(monkeypatch, f"\r{typed}\r" + ESC + ESC, rows=40) as screen:
        page.show()
    assert "Enter an http:// or https:// address with a host and optional port, or leave it empty." in screen.getvalue()
    assert not settings_path(tmp_path).exists()


@pytest.mark.usefixtures("quill")
def test_empty_options_page_starts_at_access(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    skill = tmp_path / "packaged/skills/legion-fixture"
    for role in ("overseer", "member"):
        (skill / f"{role}.options.json").write_text('{"properties": {}}', encoding="utf-8")
    output = walk_options(monkeypatch, tmp_path, "")
    for text in ("Overseer", "Member", "Letters", "Sample Studio", "No options"):
        assert text in output
    assert "❯ Access" in output


@pytest.mark.usefixtures("quill")
@pytest.mark.parametrize(("platform", "warning"), [("win32", "On Windows, Claude Code restricts file edits. Its shell commands keep full access."), ("darwin", "Limited has not been tried on macOS.")])
def test_access_explains_platform_limits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, platform: str, warning: str) -> None:
    monkeypatch.setattr(_member_mode, "sys", Mock(platform=platform))
    choose_options(tmp_path, {})
    press_after_a_change(monkeypatch, tmp_path, "\r" + UP, warning, lambda: None, "\r", "Counts from the next start.")
    member = options(PostClient(Mock(), tmp_path)).groups()[0]
    assert warning in member.actions[0].help


@pytest.mark.usefixtures("quill")
def test_member_access_locks_tool_mode_until_custom_is_chosen(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    choose_options(tmp_path, {"member": {"fixture": {"mode": "Limited"}}})
    access_page = "Options / Local members / Access"
    press_after_a_change(monkeypatch, tmp_path, "\r", access_page, lambda: None, UP * 2 + "\r", "Counts from the next start.")
    settings = settings_path(tmp_path)
    assert json.loads(settings.read_text(encoding="utf-8"))["member_mode"] == "Full access"
    member = options(PostClient(Mock(), tmp_path)).groups()[1]
    mode = next(row for row in member.actions if row.id.endswith(":mode"))
    assert mode.label.role == "side"
    assert mode.run is None
    assert [(cell.text, cell.role) for cell in mode.cells] == [("Full access", "side")]
    walk_options(monkeypatch, tmp_path, DOWN + "\r")
    assert saved_options(tmp_path) == {"member": {"fixture": {"mode": "Limited", "quiet": True}}}
    press_after_a_change(monkeypatch, tmp_path, "\r", access_page, lambda: None, DOWN * 2 + "\r", "Counts from the next start.")
    assert "member_mode" not in json.loads(settings.read_text(encoding="utf-8"))
    member = options(PostClient(Mock(), tmp_path)).groups()[1]
    mode = next(row for row in member.actions if row.id.endswith(":mode"))
    assert mode.run is not None
    assert mode.cells[0].text == "Limited"


@pytest.mark.usefixtures("quill")
def test_the_help_line_stands_only_below_the_current_row(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    page = options(PostClient(Mock(), tmp_path))
    page.selected = "member:fixture:mode"
    with terminal(monkeypatch, ESC, rows=40) as screen:
        page.show()
    output = screen.getvalue()
    assert output.index("Local members") < output.index("Member") < output.index("Sample Studio") < output.index("Overseer") < output.index("Letters")
    assert "❯   Mode" in output
    assert "      What a member may do." in output
    assert "Says less." not in output
    assert "How long Inbox keeps them." not in output
    assert not settings_path(tmp_path).exists()


@pytest.mark.usefixtures("quill")
def test_all_help_starts_in_one_column(tmp_path: Path) -> None:
    page = options(PostClient(Mock(), tmp_path))
    hints = [action.help for group in page.groups() for action in group.actions if action.help]
    assert len(hints) >= 5
    assert {len(hint) - len(hint.lstrip()) for hint in hints} == {4}


@pytest.mark.usefixtures("quill")
def test_a_switch_turns_with_enter_and_only_differences_are_saved(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    keys = DOWN * 2 + "\r"
    output = walk_options(monkeypatch, tmp_path, keys)
    assert "Counts from the next start." in output
    assert saved_options(tmp_path) == {"member": {"fixture": {"quiet": True}}}
    walk_options(monkeypatch, tmp_path, keys)
    assert saved_options(tmp_path) is None


@pytest.mark.usefixtures("quill")
def test_a_choice_shows_its_values_and_escape_keeps_it(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    choose_options(tmp_path, {"overseer": {"fixture": {"mode": "full rights"}}})
    with terminal(monkeypatch, None, rows=40) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def look_at_the_values() -> None:
            try:
                pipe.send_text(DOWN * 3 + "\r")
                eventually(lambda: "safer (default)" in screen.getvalue(), "values", timeout=5)
                pipe.send_text(ESC)
            finally:
                pipe.send_text("\x03")

        checking = driver.submit(look_at_the_values)
        with suppress(KeyboardInterrupt):
            options(PostClient(Mock(), tmp_path)).show()
        checking.result()
    output = screen.getvalue()
    assert "Options / Overseer / Sample Studio / Mode" in output
    assert "❯ full rights" in output
    assert "Counts from the next start." not in output
    assert saved_options(tmp_path) == {"overseer": {"fixture": {"mode": "full rights"}}}
    walk_options(monkeypatch, tmp_path, DOWN * 3 + "\r\r")
    assert saved_options(tmp_path) == {"overseer": {"fixture": {"mode": "full rights"}}}
    # The list starts at the present value, so one step up is the default.
    walk_options(monkeypatch, tmp_path, DOWN * 3 + "\r" + UP + "\r")
    assert saved_options(tmp_path) is None


@pytest.mark.usefixtures("quill")
def test_a_lost_choice_is_explained_until_the_next_change_of_its_tool_and_role(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    overseer = {"fixture": {"mode": "gone"}}
    choose_options(tmp_path, {"overseer": overseer, "member": {"fixture": {"quiet": "gone", "old": True}, "elsewhere": {"old": True}}})
    output = walk_options(monkeypatch, tmp_path, "", color=True)
    assert "Your earlier choice is gone." in output
    # Sand.
    assert "38;2;168;152;120" in output

    walk_options(monkeypatch, tmp_path, DOWN * 2 + "\r")
    assert saved_options(tmp_path) == {"overseer": overseer, "member": {"fixture": {"quiet": True}, "elsewhere": {"old": True}}}
    # Choosing the shown default clears the lost choice too.
    walk_options(monkeypatch, tmp_path, DOWN * 3 + "\r\r")
    assert saved_options(tmp_path) == {"member": {"fixture": {"quiet": True}, "elsewhere": {"old": True}}}


@pytest.mark.usefixtures("quill")
def test_a_choice_keeps_what_another_window_saved_meanwhile(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    with terminal(monkeypatch, None, rows=40) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def walk() -> None:
            try:
                pipe.send_text(DOWN + "\r")
                eventually(lambda: "Options / Member" in screen.getvalue(), "values", timeout=5)
                choose_options(tmp_path, {"member": {"fixture": {"quiet": True}}})
                pipe.send_text(DOWN + "\r")
                eventually(lambda: "Counts from the next start." in screen.getvalue(), "saved", timeout=5)
            finally:
                pipe.send_text("\x03")

        checking = driver.submit(walk)
        with suppress(KeyboardInterrupt):
            options(PostClient(Mock(), tmp_path)).show()
        checking.result()
    assert saved_options(tmp_path) == {"member": {"fixture": {"mode": "Limited", "quiet": True}}}


def member_schema(home: Path, properties: dict[str, object]) -> None:
    path = home / "packaged/skills/legion-fixture/member.options.json"
    path.write_text(json.dumps({"properties": properties}), encoding="utf-8")


def press_after_a_change(monkeypatch: pytest.MonkeyPatch, home: Path, opening: str, shown_then: str, meanwhile: Callable[[], None], keys: str, result: str) -> str:
    with terminal(monkeypatch, None, rows=40) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def walk() -> None:
            try:
                pipe.send_text(opening)
                eventually(lambda: shown_then in "\n".join(vt_screen.shown(screen.getvalue(), 100, 40)), shown_then, timeout=5)
                meanwhile()
                pipe.send_text(keys)
                eventually(lambda: result in screen.getvalue(), result, timeout=5)
            finally:
                pipe.send_text("\x03")

        checking = driver.submit(walk)
        with suppress(KeyboardInterrupt):
            options(PostClient(Mock(), home)).show()
        checking.result()
    return screen.getvalue()


@pytest.mark.usefixtures("quill")
def test_a_switch_saves_the_value_the_owner_saw_as_the_other_one(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    turned_on = partial(choose_options, tmp_path, {"member": {"fixture": {"quiet": True}}})
    press_after_a_change(monkeypatch, tmp_path, DOWN * 2, "Says less.", turned_on, "\r", "Counts from the next start.")
    assert saved_options(tmp_path) == {"member": {"fixture": {"quiet": True}}}


@pytest.mark.usefixtures("quill")
def test_an_option_that_is_gone_at_the_save_writes_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    choose_options(tmp_path, {"member": {"fixture": {"quiet": True}}})
    before = settings_path(tmp_path).read_bytes()
    removed = partial(member_schema, tmp_path, {})
    output = press_after_a_change(monkeypatch, tmp_path, DOWN + "\r", "Options / Member", removed, DOWN + "\r", "No options")
    assert "Counts from the next start." not in output
    assert settings_path(tmp_path).read_bytes() == before


@pytest.mark.usefixtures("quill")
def test_a_wrapped_help_below_a_stacked_row_stays_in_sight(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    long_help = "What a member may do on this computer and on a worker, to the end."
    member_schema(tmp_path, {"mode": MEMBER_RIGHTS | {"description": long_help}})
    with terminal(monkeypatch, None, columns=30, rows=14) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def walk() -> None:
            try:
                pipe.send_text(DOWN)
                eventually(lambda: "the end." in " ".join(" ".join(vt_screen.shown(screen.getvalue(), 30, 14)).split()), "the whole help", timeout=5)
            finally:
                pipe.send_text("\x03")

        checking = driver.submit(walk)
        with suppress(KeyboardInterrupt):
            options(PostClient(Mock(), tmp_path)).show()
        checking.result()


@pytest.mark.usefixtures("quill")
def test_a_choice_with_an_empty_list_is_not_read_as_a_switch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    member_schema(tmp_path, {"format": {"type": "string", "enum": [], "default": "plain", "title": "Format"}})
    assert "plain" in walk_options(monkeypatch, tmp_path, "")


@pytest.mark.usefixtures("quill")
def test_unreadable_settings_show_no_value_and_save_nothing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    settings_path(tmp_path).parent.mkdir(parents=True)
    settings_path(tmp_path).write_text("{", encoding="utf-8")
    output = walk_options(monkeypatch, tmp_path, "\r")
    assert "unknown" in output
    assert "Your settings are damaged." in output
    assert settings_path(tmp_path).read_text(encoding="utf-8") == "{"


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


@pytest.mark.parametrize(("answer", "saved"), [(" Yes \r", 1), ("no\r" + ESC, None)])
def test_fewer_days_with_letters_that_go_ask_first(monkeypatch: pytest.MonkeyPatch, app: FastAPI, owner: PostClient, clock: Clock, answer: str, saved: int | None) -> None:
    post: PostServices = app.state.mail
    old = [finished(post, clock, name, days_ago=2) for name in ("one", "two")]
    recent = finished(post, clock, "recent")

    output = change(monkeypatch, owner, BACKSPACE + "1\r" + answer)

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
        settings_path(tmp_path).write_text('{"schemaVersion":1,"agents":[]}', encoding="utf-8")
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
            letters_options(owner).show()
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
        letters_options(owner).show()
    assert "How long Inbox keeps" in screen.getvalue()
    assert "them." in screen.getvalue()
    assert saved_days(owner.home) == 3


@pytest.mark.parametrize(("days", "expected"), [(None, 2), (1, 1)])
def test_with_one_day_today_is_narrower_than_the_last_day(app: FastAPI, owner: PostClient, clock: Clock, days: int | None, expected: int) -> None:
    choose_days(owner.home, 1)
    # Noon, so that 18 hours ago is yesterday.
    clock.now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0).timestamp()
    post: PostServices = app.state.mail
    finished(post, clock, "yesterday", days_ago=18 / 24)
    finished(post, clock, "today")
    listing = post.inbox.list(InboxRequest(action="finished", days=days))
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
