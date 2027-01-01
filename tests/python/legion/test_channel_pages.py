import io
import logging
import re
import shutil
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Event, RLock
from typing import Any, cast

import httpx
import pytest
import test_post_door
from cli_runner import terminal
from fastapi import FastAPI
from fastapi.testclient import TestClient
from legion.cli._page_builders import open_channels, start_page
from legion.host._channel_client import ChannelClient
from legion.host._post_client import PostClient
from legion.host._program_data import NewProgram
from legion.host._service_folder import ServiceFolder
from legion.host._service_state import ServiceState
from legion.services.guardians._guardian import Guardian
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post.channels import (
    Capabilities,
    ChannelOverview,
    Mode,
    Pick,
    Topic,
    TopicChange,
)
from legion.services.post.letters import PostServices
from legion.services.stores import Stores
from post_fixtures import mailbox, open_test_post, set_test_topic
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from waiting import eventually

ENTER = "\r"
ESC = "\x1b"
UP = "\x1b[A"
DOWN = "\x1b[B"
KEY = re.compile(r"ps-[A-Za-z0-9_-]{43}")

app = test_post_door.app
client = test_post_door.client
notices = test_post_door.notices
state = test_post_door.state


@pytest.fixture
def answer_commands() -> bool:
    return True


@pytest.fixture
def service(tmp_path: Path, state: ServiceState) -> Iterator[Callable[[], None]]:
    # The service runs until the test calls this.
    folder = ServiceFolder(tmp_path)
    folder.publish(state)
    with ExitStack() as held:
        held.enter_context(folder.acquire())
        yield held.close


class PageClient(TestClient):
    # An open page reads from its own thread, and the test client serves one thread at a time.

    def __init__(self, app: FastAPI) -> None:
        super().__init__(app)
        self.lock = RLock()
        self.left = False

    def request(self, *args: Any, **kwargs: Any) -> httpx.Response:
        with self.lock:
            if self.left:
                raise RuntimeError("The client has been closed.")
            return super().request(*args, **kwargs)

    def __exit__(self, *args: object) -> None:
        with self.lock:
            self.left = True
            super().__exit__(*args)


@pytest.fixture
def channels(tmp_path: Path, client: TestClient, service: Callable[[], None], monkeypatch: pytest.MonkeyPatch) -> ChannelClient:
    # The owner's calls, with the service running.
    del service  # asked for only to be running
    # The pages open their own connection to the same service.
    monkeypatch.setattr("legion.host._post_client.post_http", lambda _timeout: PageClient(cast(FastAPI, client.app)))
    GuardianStore(tmp_path).create_guardian(Guardian("stone", "Stone", ["Review work"]), "# Stone")
    return ChannelClient(PostClient(client, tmp_path))


@pytest.fixture
def store(client: TestClient) -> PostServices:
    # The store of the service, for what another window does.
    return cast(FastAPI, client.app).state.mail


def hidden(screen: str) -> str:
    return KEY.sub("ps-<hidden>", screen)


class Screen:
    def __init__(self, output: io.StringIO, pipe: PipeInput) -> None:
        self.output = output
        self.pipe = pipe
        self.mark = 0

    def press(self, keys: str) -> None:
        self.mark = len(self.output.getvalue())
        self.pipe.send_text(keys)

    def see(self, text: str) -> None:
        # Wait for `text` among what was drawn since the last keys.
        eventually(lambda: text in self.output.getvalue()[self.mark :], f"{text!r} on the screen", timeout=10)

    def step(self, keys: str, text: str) -> None:
        self.press(keys)
        self.see(text)

    def key(self) -> str:
        # The key that the waiting page shows.
        self.see("Waiting for the program")
        [key] = KEY.findall(self.output.getvalue())
        return key


def program(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def add(channels: ChannelClient, client: TestClient, *, name: str = "Fern", mode: Mode = "simple", both: bool = False) -> str:
    # An own program that has already made its first call. Return its key.
    modes: frozenset[Mode] = frozenset({"simple", "topics"}) if both else frozenset({mode})
    capabilities = Capabilities(incoming=frozenset({"text"}), outgoing=frozenset({"text"}), modes=modes)
    key = channels.add(NewProgram(name=name, mode=mode, capabilities=capabilities)).key.get_secret_value()
    assert client.get("/channel", headers=program(key)).status_code == 200
    return key


def found(channels: ChannelClient, channel: str = "fern") -> ChannelOverview:
    item = channels.find(channel)
    assert item is not None
    return item


def save_topic(home: Path, topic: Topic) -> None:
    with open_test_post(home, session_exists=lambda _: True) as post:
        set_test_topic(post, "fern", topic)


def play(monkeypatch: pytest.MonkeyPatch, home: Path, keys: str, *, columns: int = 100, rows: int = 60) -> str:
    # Open Channels, press the keys and return what the screen showed.
    with terminal(monkeypatch, keys, columns=columns, rows=rows) as screen:
        show(home, screen)
    return screen.getvalue()


def show(home: Path, screen: io.StringIO) -> None:
    try:
        open_channels(Stores(home), color=False)
    except KeyboardInterrupt:
        # The keys ran out before the owner left: fail this test, not the whole run.
        raise AssertionError("Still on a page:\n" + hidden(screen.getvalue()[-2500:])) from None


def drive(
    monkeypatch: pytest.MonkeyPatch,
    home: Path,
    act: Callable[["Screen"], None],
    *,
    size: list[int] | None = None,
    open_page: Callable[[], None] | None = None,
) -> str:
    # Open a page and let `act` press keys as the screen changes.
    with terminal(monkeypatch, None, columns=100, rows=60, size=size) as output, ThreadPoolExecutor(max_workers=1) as driver:
        screen = Screen(output, cast(PipeInput, get_app_session().input))

        left = Event()

        def drive_pages() -> None:
            try:
                act(screen)
            except BaseException:
                screen.press("\x03")
                raise
            if not left.wait(10):  # wait-ok: keys that leave a page open must not hang the test
                screen.press("\x03")
                raise AssertionError("The last keys did not leave the page")

        driving = driver.submit(drive_pages)
        try:
            if open_page is None:
                show(home, output)
            else:
                open_page()
        finally:
            left.set()
            driving.result()
    return output.getvalue()


def test_owner_connects_a_program_and_the_key_stays_on_that_page(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    client: TestClient,
    channels: ChannelClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    keys: list[str] = []

    def connect(screen: Screen) -> None:
        screen.step(ENTER, "How this channel is shown in Legion")
        assert "Name" in screen.output.getvalue()
        assert not re.search(r"\bID\b", screen.output.getvalue())
        screen.step(ENTER + "  " + ENTER, "Enter a name")
        screen.press("\x15Fern_🪴" + ENTER + DOWN * 10 + ENTER)
        keys.append(screen.key())
        assert found(channels).state == "waiting"
        connected = client.get("/channel", headers=program(keys[0])).status_code
        assert connected == 200
        screen.see("What is it for?")
        screen.see("a Guardian answers and can start work")
        screen.press(ENTER)
        screen.see("Which Guardian?")
        screen.press(ENTER)
        screen.see("Connected Fern_🪴")
        screen.press(ESC)

    first = drive(monkeypatch, tmp_path, connect)
    assert "Address file" in first
    assert "address.json" in first
    assert "✓ Connected" in first
    [topic] = found(channels).topics
    assert (topic.purpose, topic.guardians) == ("talk", frozenset({"stone"}))

    # Later pages, files and logs never show it.
    [key] = keys

    def look(screen: Screen) -> None:
        screen.step(ENTER, "Connection")
        screen.step(ESC, "Connect a channel")
        screen.step(DOWN + ENTER, "Used for")
        screen.press(ESC + ESC)

    if key in drive(monkeypatch, tmp_path, look):
        pytest.fail("a later page showed the key")
    if key in caplog.text:
        pytest.fail("the log showed the key")
    for path in tmp_path.rglob("*"):
        if path.is_file() and path.name != "service.lock":
            assert key.encode() not in path.read_bytes(), path


def test_follow_takes_repositories_guardians_and_what_to_send(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    add(channels, client)
    shop = mailbox(tmp_path, "shop", "stone")

    def follow(screen: Screen) -> None:
        screen.step(DOWN + ENTER, "Fern / all messages")
        screen.step(ENTER, "What is it for?")
        screen.step(DOWN + ENTER, "What to send")
        screen.step(DOWN + ENTER, "Which repositories?")
        screen.step(DOWN + ENTER, "Tab completes it")
        screen.step(str(shop) + ENTER, "Use this repository")
        screen.step(ENTER, "Which repositories?")
        screen.step(ESC, "What to send")
        screen.step(DOWN + ENTER, "Which Guardians?")
        screen.step(DOWN + ENTER, "✓ Stone")
        screen.step(ESC, "What to send")
        screen.step(DOWN + ENTER, "Only messages that fit")
        screen.step("only releases" + ESC, "Save the changes?")
        screen.step(ENTER, "only releases")
        screen.step(ESC, "→  shop · Stone  only releases")
        screen.see("⇄  talk with a Guardian · →  follow the work · ←  leave messages")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, follow)
    [topic] = found(channels).topics
    assert (topic.purpose, topic.repositories, topic.guardians, topic.what_to_send) == ("follow", frozenset({shop.resolve()}), frozenset({"stone"}), "only releases")


def test_leave_shows_the_repository_before_it_saves(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    add(channels, client)
    blog = mailbox(tmp_path, "blog", "stone")

    def leave(screen: Screen) -> None:
        screen.step(DOWN + ENTER, "Fern / all messages")
        screen.step(ENTER, "What is it for?")
        screen.step(DOWN * 2 + ENTER, "Tab completes it")
        # Leaving the folder question changes nothing.
        screen.step(ESC, "not used yet")
        assert found(channels).topics == []
        screen.step(ENTER, "What is it for?")
        screen.step(DOWN * 2 + ENTER, "Tab completes it")
        screen.step("blog" + ENTER, "Enter the full path of a folder")
        screen.step(ESC, "not used yet")
        screen.step(ENTER, "What is it for?")
        screen.step(DOWN * 2 + ENTER, "Tab completes it")
        screen.step(str(blog) + ENTER, "Use this repository")
        screen.step(ENTER, "What comes in")
        screen.step(ESC, "←  blog")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, leave)
    [topic] = found(channels).topics
    assert topic.repositories == frozenset({blog.resolve()})


def test_owner_adds_renames_and_deletes_a_topic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    add(channels, client, mode="topics")
    create = ENTER + DOWN * 2 + ENTER + "shop" + ENTER + ESC
    output = play(monkeypatch, tmp_path, create + ESC + ESC)
    assert "Fern / shop" in output
    [topic] = found(channels).topics
    assert (topic.name, topic.purpose) == ("shop", None)

    output = play(monkeypatch, tmp_path, DOWN * 2 + ENTER + ENTER + "-news" + ENTER + ESC + ESC)
    [topic] = found(channels).topics
    assert topic.name == "shop-news"

    output = play(monkeypatch, tmp_path, DOWN * 2 + ENTER + UP * 2 + ENTER + "yes" + ENTER + ESC)
    assert "Delete this topic?" in output
    assert "Deleted the topic" in output
    assert found(channels).topics == []


def test_fewer_capabilities_say_what_stops_and_ask(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    add(channels, client)
    save_topic(tmp_path, Topic(name="Fern", purpose="talk", guardians=frozenset({"stone"})))

    def take_text_away(screen: Screen) -> None:
        screen.step(ENTER, "Capabilities")
        screen.step(DOWN * 6 + ENTER, "Stop what the channel is used for?")
        screen.see("⇄  Stone")
        screen.step("no" + ENTER, "Capabilities")
        assert "text" in found(channels).channel.capabilities.outgoing
        # The cursor stays on the capability.
        screen.step(ENTER, "Stop what the channel is used for?")
        screen.step("yes" + ENTER, "Stopped: Switch on something under From Legion")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, take_text_away)
    assert found(channels).channel.capabilities.outgoing == frozenset()


@pytest.mark.parametrize("answer_commands", [False])
def test_both_switches_of_the_mode(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    access = program(add(channels, client, mode="topics", both=True))
    save_topic(tmp_path, Topic(id="shop", name="shop", purpose="follow"))
    # Name, outside topics, shop, add, mode.
    switch = ENTER + DOWN * 4 + ENTER

    def rest(screen: Screen) -> None:
        screen.step(switch, "1 topic comes back in topics mode")
        screen.see("waiting for the channel")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, rest)
    assert found(channels).channel.mode == "simple"
    assert [topic.name for topic in found(channels).topics] == ["shop"]

    def restore(screen: Screen) -> None:
        screen.step(ENTER, "1 topic comes back")
        screen.see("waiting for the channel")
        screen.see("Capabilities")
        screen.press(DOWN * 2 + ENTER)

        def commands() -> list[dict]:
            entries = client.get("/channel/entries", headers=access).json()
            return entries if any(entry.get("mode") == "topics" for entry in entries) else []

        for entry in eventually(commands, "the new mode command"):
            assert client.post(f"/channel/entries/{entry['id']}/result", json={"status": "done"}, headers=access).status_code == 204
        screen.see("Add a topic")
        topics_page = screen.output.getvalue()[screen.mark :].split("Add a topic", 1)[1]
        assert "waiting for the channel" not in topics_page
        assert found(channels).commands == []
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, restore)
    assert found(channels).channel.mode == "topics"


def test_a_new_key_stops_the_old_one(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    old = add(channels, client)

    def change(screen: Screen) -> None:
        # The key stands above Delete and Back.
        screen.press(ENTER + UP * 3 + ENTER)
        screen.see("Change the key?")
        screen.press("yes" + ENTER)
        key = screen.key()
        if key == old:
            pytest.fail("the key did not change")
        statuses = [client.get("/channel", headers=program(value)).status_code for value in (old, key)]
        assert statuses == [401, 200]
        screen.see("Connected")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, change)
    assert found(channels).state == "connected"


def test_failed_messages_are_sent_again_and_may_have_arrived_stands_apart(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    key = add(channels, client)
    save_topic(tmp_path, Topic(name="Fern", purpose="talk", guardians=frozenset({"stone"})))

    def report(status: str) -> str:
        [entry] = client.get("/channel/entries", headers=program(key)).json()
        assert client.get(f"/channel/entries/{entry['id']}", headers=program(key)).json()["text"] == "This is a test message from Legion."
        body = {"status": status, **({"reason": "unavailable"} if status == "failed" else {})}
        assert client.post(f"/channel/entries/{entry['id']}/result", headers=program(key), json=body).status_code == 204
        return entry["id"]

    output = play(monkeypatch, tmp_path, ENTER + UP * 4 + ENTER + ESC + ESC)
    assert "Queued a test message for all messages." in output
    first = report("failed")

    output = play(monkeypatch, tmp_path, ESC)
    assert "1 message failed" in output
    assert "The channel is unavailable" in output

    def send_again(screen: Screen) -> None:
        screen.step(ENTER, "Failed messages")
        # Name, all messages, then the failed message.
        screen.step(DOWN * 2 + ENTER, "Sent again")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, send_again)
    assert found(channels).failed == []
    assert report("unconfirmed") != first

    def look(screen: Screen) -> None:
        screen.see("1 may have arrived")
        screen.step(ENTER, "May have arrived")
        screen.press(ESC + ESC)

    output = drive(monkeypatch, tmp_path, look)
    assert "Send again" not in output
    assert "Failed messages" not in output


def test_a_channel_deleted_in_another_window_says_so(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    add(channels, client)

    def delete_elsewhere(screen: Screen) -> None:
        screen.press(ENTER)
        screen.see("Capabilities")
        channels.remove("fern", frozenset())
        screen.press(DOWN + ENTER)
        screen.see("This channel was deleted.")
        screen.press(ESC)

    output = drive(monkeypatch, tmp_path, delete_elsewhere)
    assert "No channels are connected yet." in output


def test_owner_deletes_a_channel(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    key = add(channels, client)
    output = play(monkeypatch, tmp_path, ENTER + UP * 2 + ENTER + "yes" + ENTER + ESC)
    assert "Delete this channel?" in output
    assert "Deleted the channel" in output
    assert channels.channels() == []
    assert client.get("/channel", headers=program(key)).status_code == 401


def test_a_stopped_service_is_one_line(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    output = play(monkeypatch, tmp_path, ESC)
    assert "Post needs the Legion service." in output
    assert "Connect a channel" not in output
    assert not (tmp_path / ".legion/service").exists()


def test_a_hostile_name_in_a_narrow_window_is_plain_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    add(channels, client, name="Bad\x1b]52;c;aGk=\x07\nname")
    output = play(monkeypatch, tmp_path, ENTER + UP * 2 + ENTER + ESC + ESC + ESC, columns=40)
    assert "Delete this channel?" in output
    assert "\x1b]52" not in output
    assert "\x07" not in output
    assert "]52;c;aGk=" in output


def test_start_page_counts_the_channels(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    add(channels, client)
    with terminal(monkeypatch, None, rows=30) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def leave_after_count() -> None:
            try:
                eventually(lambda: "1 connected" in screen.getvalue(), "Channels preview", timeout=10)
            finally:
                pipe.send_text(UP + ENTER)

        leaving = driver.submit(leave_after_count)
        assert start_page(Stores(tmp_path), "legion", no_color=True, launch=lambda *_: 0).show() == 0
        leaving.result()


def talk(home: Path, channels: ChannelClient, client: TestClient) -> None:
    add(channels, client)
    save_topic(home, Topic(name="Fern", purpose="talk", guardians=frozenset({"stone"})))


# The channel, then its only place. On its page: Purpose, Guardian, Repository, Orders.
_PLACE = DOWN + ENTER
_ORDERS = _PLACE + DOWN * 3


def test_owner_allows_and_takes_back_orders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    talk(tmp_path, channels, client)

    def switch(screen: Screen) -> None:
        screen.step(_ORDERS, "Deleting a message in the chat does not end its order.")
        screen.see("Edit it or switch Orders off.")
        screen.see("can give orders in your name.")
        screen.step(ENTER, "Type yes to allow orders")
        screen.see("Allow orders?")
        screen.see("Fern / all messages")
        screen.see("any repository")
        screen.see("Anyone who controls this channel")
        screen.step("no" + ENTER, "Orders")
        assert not found(channels).topics[0].orders
        screen.step(ENTER, "Type yes to allow orders")
        screen.step("yes" + ENTER, "Orders are on. Messages written from ")
        screen.see("◆ you can give orders")
        screen.step(ESC, "◆ you can give orders")  # the list of channels
        screen.press(ESC)

    drive(monkeypatch, tmp_path, switch)
    assert found(channels).topics[0].orders

    output = play(monkeypatch, tmp_path, _ORDERS + ENTER + ESC + ESC)
    assert "Orders are off." in output
    assert "Allow orders?" not in output
    assert not found(channels).topics[0].orders


def test_the_page_says_when_orders_are_off_again_right_after_the_switch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    talk(tmp_path, channels, client)
    allow = ChannelClient.allow_orders

    def another_window_takes_it_back(own: ChannelClient, channel_id: str, topic_id: str | None, revision: str) -> None:
        allow(own, channel_id, topic_id, revision)
        own.withdraw_orders(channel_id, topic_id)

    monkeypatch.setattr(ChannelClient, "allow_orders", another_window_takes_it_back)

    def switch(screen: Screen) -> None:
        screen.step(_ORDERS + ENTER, "Type yes to allow orders")
        screen.step("yes" + ENTER, "Orders are off.")
        screen.press(ESC + ESC + ESC)

    drive(monkeypatch, tmp_path, switch)


def test_the_switch_of_a_stopped_topic_stays_while_orders_are_on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    talk(tmp_path, channels, client)
    shop = tmp_path / "shop"
    (shop / ".git").mkdir(parents=True)
    channels.change_topic("fern", None, TopicChange(repositories=Pick(action="only", value=str(shop))))
    channels.allow_orders("fern", None, found(channels).topics[0].revision)
    shutil.rmtree(shop)

    def switch(screen: Screen) -> None:
        screen.step(_PLACE, "Orders          ◆")
        screen.see("Stopped")
        screen.step(DOWN * 3 + ENTER, "Orders are off.")
        screen.press(ESC + ESC + ESC)

    drive(monkeypatch, tmp_path, switch)
    [topic] = found(channels).topics
    assert topic.stopped
    assert not topic.orders
    assert "Orders" not in play(monkeypatch, tmp_path, _PLACE + ESC + ESC)


def test_the_box_comes_again_when_another_window_changed_the_topic(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    talk(tmp_path, channels, client)
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Ship work"]), "# River")

    def switch(screen: Screen) -> None:
        screen.step(_ORDERS + ENTER, "Type yes to allow orders")
        channels.change_topic("fern", None, TopicChange(guardians=Pick(action="only", value="river")))
        screen.step("yes" + ENTER, "Nothing was switched on. The topic is different now.")
        screen.see("River")
        assert not found(channels).topics[0].orders
        screen.step("yes" + ENTER, "Orders are on.")
        screen.press(ESC + ESC + ESC)

    drive(monkeypatch, tmp_path, switch)
    assert found(channels).topics[0].orders


def test_a_change_of_the_topic_says_that_orders_are_off(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    talk(tmp_path, channels, client)
    GuardianStore(tmp_path).create_guardian(Guardian("river", "River", ["Ship work"]), "# River")
    channels.allow_orders("fern", None, found(channels).topics[0].revision)

    def change(screen: Screen) -> None:
        screen.step(_PLACE, "Orders          ◆")
        channels.change_topic("fern", None, TopicChange(guardians=Pick(action="only", value="river")))
        # The page reads the topic again after the next action.
        screen.step(DOWN * 2 + ENTER, "Which repository?")
        screen.step(ENTER, "Orders are off.")
        screen.press(ESC + ESC + ESC)

    drive(monkeypatch, tmp_path, change)
