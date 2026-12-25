# The page that shows a new key: every way off it, and small windows.

import io
import logging
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast

import pytest
from cli_runner import terminal
from fastapi.testclient import TestClient
from legion.cli._page_builders import open_channels
from legion.host._channel_client import ChannelClient
from legion.services.post.channels import Topic
from legion.services.post.letters import PostServices
from legion.services.stores import Stores
from post_fixtures import set_test_topic
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from test_channel_pages import (
    DOWN,
    ENTER,
    ESC,
    KEY,
    UP,
    Screen,
    add,
    app,
    channels,
    client,
    drive,
    notices,
    program,
    service,
    state,
    store,
)
from vt_screen import shown
from waiting import eventually

__all__ = ["app", "channels", "client", "notices", "service", "state", "store"]

# The key stands above Delete and Back.
_CHANGE_KEY = ENTER + UP * 3 + ENTER
_LEFT_SCREEN = "\x1b[?1049l"


@pytest.mark.parametrize("ending", ["connected", "escape", "interrupt", "expired", "stopped", "rotated"])
def test_the_key_leaves_the_screen_with_its_page(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices, service: Callable[[], None], caplog: pytest.LogCaptureFixture, ending: str
) -> None:
    caplog.set_level(logging.DEBUG)
    add(channels, client)
    keys: list[str] = []
    says = {
        "connected": "Connected",
        "escape": "The channel stays.",
        "expired": "The key expired.",
        "stopped": "Post needs the Legion service.",
        "rotated": "The key was changed in another window.",
    }

    def act(screen: Screen) -> None:
        screen.press(_CHANGE_KEY)
        screen.see("Change the key?")
        screen.press("yes" + ENTER)
        keys.append(screen.key())
        screen.mark = len(screen.output.getvalue())
        if ending == "connected":
            status = client.get("/channel", headers=program(keys[0])).status_code
            assert status == 200
        elif ending == "escape":
            screen.press(ESC)
        elif ending == "interrupt":
            screen.press("\x03")
            return
        elif ending == "expired":
            store.keys.clock = lambda: time.time() + 601
        elif ending == "stopped":
            service()
        else:
            # The other window makes a key and its program connects with it.
            other = store.keys.issue("fern").value
            status = client.get("/channel", headers=program(other)).status_code
            assert status == 200
        screen.see(says[ending])
        screen.press(ESC if ending == "stopped" else ESC + ESC)

    if ending == "interrupt":
        with terminal(monkeypatch, None, columns=100, rows=60) as output, ThreadPoolExecutor(max_workers=1) as driver:
            driving = driver.submit(act, Screen(output, cast(PipeInput, get_app_session().input)))
            with pytest.raises(KeyboardInterrupt):
                open_channels(Stores(tmp_path), "legion", color=False)
            driving.result()
        everything = output.getvalue()
    else:
        everything = drive(monkeypatch, tmp_path, act)

    # The key page leaves the alternate screen, and nothing after that draws the key.
    after = everything[everything.index(_LEFT_SCREEN, everything.index(keys[0])) :]
    if keys[0] in after:
        pytest.fail("the key was drawn after its page closed")
    if ending == "rotated":
        claimed = "Connected" in everything[everything.index(says[ending]) - 200 : everything.index(says[ending])]
        assert not claimed
    if keys[0] in caplog.text + client.get("/post/owner/channels").text:
        pytest.fail("the key is in a log or in the list of channels")
    for path in tmp_path.rglob("*"):
        if path.is_file() and path.name != "service.lock" and keys[0].encode() in path.read_bytes():
            pytest.fail(f"the key is in {path.name}")


def visible(output: io.StringIO, size: list[int]) -> str:
    # The lines on the screen without their indent, so a wrapped value reads as one.
    return "".join(line.strip() for line in shown(output.getvalue(), size[0], size[1]))


def scroll_to(screen: Screen, size: list[int], wanted: Callable[[str], bool], what: str) -> None:
    for _ in range(40):
        if wanted(visible(screen.output, size)):
            return
        before = len(screen.output.getvalue())
        screen.pipe.send_text(DOWN)
        try:
            eventually(lambda before=before: len(screen.output.getvalue()) > before, "a redraw", timeout=1)
        except AssertionError:
            break
    eventually(lambda: wanted(visible(screen.output, size)), what, timeout=2)


@pytest.mark.parametrize("start", [[100, 60], [30, 8]], ids=["resized", "small"])
def test_the_key_stays_reachable_in_a_small_window(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, start: list[int]) -> None:
    add(channels, client)
    size = list(start)

    def act(screen: Screen) -> None:
        screen.press(_CHANGE_KEY)
        screen.see("Change the key?")
        screen.step("yes" + ENTER, "New key")
        # In a small window the key stands below the first lines.
        size[:] = [30, 8]
        scroll_to(screen, size, lambda text: KEY.search(text) is not None, "the whole key")
        hint = "Esc" in visible(screen.output, size)
        assert hint
        screen.step(ESC, "The channel stays.")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, act, size=size)


def test_a_long_red_box_scrolls_and_still_takes_yes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, client: TestClient, channels: ChannelClient, store: PostServices) -> None:
    add(channels, client, mode="topics")
    for number in range(8):
        set_test_topic(store, "fern", Topic(id=f"t{number}", name=f"topic-{number}", purpose="follow"))
    size = [30, 8]

    def act(screen: Screen) -> None:
        screen.step(ENTER, "Fern")
        screen.step(UP * 2 + ENTER, "Delete this channel?")
        scroll_to(screen, size, lambda text: "topic-7" in text, "the last topic")
        screen.step("yes" + ENTER, "Deleted the")
        screen.press(ESC)

    drive(monkeypatch, tmp_path, act, size=size)
    assert channels.channels() == []
