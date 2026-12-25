from pathlib import Path

import pytest
import test_channel_pages
from fastapi.testclient import TestClient
from legion.host._channel_client import ChannelClient
from legion.host._program_data import NewProgram
from legion.services.post import (
    Capabilities,
    ChannelChange,
    MenuChange,
    MenuItem,
)
from test_channel_pages import (
    DOWN,
    ENTER,
    ESC,
    UP,
    Screen,
    drive,
    found,
    play,
    program,
)

app = test_channel_pages.app
channels = test_channel_pages.channels
client = test_channel_pages.client
notices = test_channel_pages.notices
service = test_channel_pages.service
state = test_channel_pages.state

# The channel page: its name, all messages, the menu items, then "Add a menu item".
_ADD = ENTER + DOWN * 2 + ENTER
_OPEN = ENTER + DOWN * 2 + ENTER


def connect(channels: ChannelClient, client: TestClient, *, menu: bool = True) -> str:
    capabilities = Capabilities(incoming=frozenset({"text", "menu"} if menu else {"text"}), outgoing=frozenset({"text"}), modes=frozenset({"simple"}))
    key = channels.add(NewProgram(id="fern", name="Fern", mode="simple", capabilities=capabilities)).key.get_secret_value()
    assert client.get("/channel", headers=program(key)).status_code == 200
    return key


def items(channels: ChannelClient) -> tuple[MenuItem, ...]:
    return found(channels).channel.menu


def add(channels: ChannelClient, command: str, **change: str) -> None:
    channels.change("fern", ChannelChange(menu=MenuChange.model_validate({"command": command, "add": True, "description": "Review", **change})))


def test_owner_adds_an_item_and_writes_its_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    connect(channels, client)

    def write(screen: Screen) -> None:
        screen.step(ENTER, "Add a menu item")
        screen.step(DOWN * 2 + ENTER, "Command")
        screen.step("/review" + ENTER, "Description")
        screen.step("Check the pull requests" + ENTER, "Delete this menu item")
        screen.step(DOWN * 3 + ENTER, "Sent in your name")
        screen.step("Look at them all." + ESC, "Save the changes?")
        screen.step(ENTER, "Delete this menu item")
        screen.step(ESC, "/review")
        screen.press(ESC + ESC)

    output = drive(monkeypatch, tmp_path, write)

    assert "Fern / menu" in output
    assert items(channels) == (MenuItem(command="review", description="Check the pull requests", action="message", text="Look at them all."),)


def test_a_reserved_command_has_its_own_action_and_no_text(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    connect(channels, client)

    output = play(monkeypatch, tmp_path, _ADD + "status" + ENTER + "What runs" + ENTER + ESC + ESC + ESC)

    assert [(item.command, item.action) for item in items(channels)] == [("status", "status")]
    assert "Sent in your name" not in output
    assert " Text " not in output


def test_owner_changes_and_deletes_an_item(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    connect(channels, client)
    add(channels, "review")

    def change(screen: Screen) -> None:
        screen.step(_OPEN, "Delete this menu item")
        # The command, then another action.
        screen.step(ENTER, "Command")
        screen.step("er" + ENTER, "/reviewer")
        screen.step(DOWN * 2 + ENTER, "Message")
        screen.step(UP * 2 + ENTER, "Limits")
        screen.see("Delete this menu item")
        # A report has no text, so Delete is the next row.
        screen.step(DOWN + ENTER, "Delete this menu item?")
        screen.step("yes" + ENTER, "Deleted the menu item")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, change)

    assert items(channels) == ()


def test_two_windows_keep_each_others_changes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    connect(channels, client)
    add(channels, "review")

    def change(screen: Screen) -> None:
        screen.step(_OPEN, "Delete this menu item")
        channels.change("fern", ChannelChange(menu=MenuChange(command="review", text="From the other window.")))
        screen.step(DOWN + ENTER, "Description")
        screen.step(" again" + ENTER, "Review again")
        [item] = items(channels)
        assert (item.description, item.text) == ("Review again", "From the other window.")
        channels.change("fern", ChannelChange(menu=MenuChange(command="review", remove=True)))
        screen.step(ENTER, "Description")
        # The field keeps what was typed, and the way back says it again.
        screen.step(" more" + ENTER, "This menu item was deleted.")
        screen.step(ESC, "Add a menu item")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, change)

    assert items(channels) == ()


def test_a_channel_without_a_menu_shows_no_section(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient) -> None:
    connect(channels, client, menu=False)

    def look(screen: Screen) -> None:
        screen.step(ENTER, "Capabilities")
        screen.press(ESC + ESC)

    output = drive(monkeypatch, tmp_path, look)

    assert "Add a menu item" not in output
