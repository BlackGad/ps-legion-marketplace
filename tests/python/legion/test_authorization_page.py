import re
from pathlib import Path

import pytest
from cli_runner import terminal
from legion.cli._authorization_page import AuthorizationPage
from legion.services.dashboard._tokens import TokenRejectedError, TokenStore
from test_channel_key_page import scroll_to
from test_channel_pages import (
    DOWN,
    ENTER,
    ESC,
    Screen,
    drive,
)
from test_dashboard_tokens import STALE, UNAVAILABLE


_KEY = re.compile(r"lg-[A-Za-z0-9_-]{43}")


@pytest.mark.parametrize("ending", ["used", "expired", "back"])
def test_create_and_show_the_token_once(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    ending: str,
) -> None:
    now = 3600
    store = TokenStore(tmp_path, lambda: now)
    page = AuthorizationPage(store, color=False)
    keys: list[str] = []

    def act(screen: Screen) -> None:
        nonlocal now
        screen.step(ENTER, "required")
        screen.step(DOWN * 2 + ENTER, "Name")
        assert store.list() == []
        screen.step("Phone" + ENTER, "Answer available later")
        screen.step(ENTER, "Create")
        screen.step(DOWN + ENTER, "Waiting for the first sign-in")
        match = _KEY.search(screen.output.getvalue()[screen.mark :])
        assert match is not None
        keys.append(match[0])
        if ending == "used":
            assert store.check(keys[0]).right == "read and answer"
            screen.see("Signed in")
            screen.press(ESC)
        elif ending == "expired":
            now += 600
            screen.see("Token expired.")
        else:
            screen.step(ESC, "The token waits for its first sign-in.")
        screen.see("Last used")
        screen.step(ENTER, "Authorization / Phone")
        screen.press(ESC + ESC)

    output = drive(monkeypatch, tmp_path, act, open_page=page.show)
    assert "No tokens yet." in output
    assert store.list()[0].name == "Phone"
    assert store.list()[0].state == {"used": "connected", "expired": "expired", "back": "waiting"}[ending]
    after = output.index("\x1b[?1049l", output.index(keys[0]))
    if keys[0] in output[after:] or keys[0] in caplog.text:
        pytest.fail("The token appeared after the one-time screen or in a log.")


@pytest.mark.parametrize("other_window", ["", "rotate", "rights", "revoke"])
def test_edit_token_with_confirmation(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    other_window: str,
) -> None:
    store = TokenStore(tmp_path)
    issued = store.create("Tablet", "read")

    def act(screen: Screen) -> None:
        screen.step(ENTER, "Answer available later")
        screen.step(ENTER, "Change the token")
        assert store.check(issued.text).right == "read and answer"
        screen.step(ENTER, "Change the token")
        assert store.check(issued.text).right == "read"
        screen.step(DOWN + ENTER, "Change the token?")
        screen.step(ESC, "What it may do")
        assert store.check(issued.text).right == "read"
        screen.step(ENTER, "Change the token?")
        view = store.list()[0]
        if other_window:
            if other_window == "rotate":
                store.change(view)
            elif other_window == "rights":
                store.set_right(view, "read and answer")
            else:
                store.revoke(view)
            screen.step("yes" + ENTER, STALE)
        else:
            screen.step("yes" + ENTER, "Waiting for the first sign-in")
            with pytest.raises(TokenRejectedError):
                store.check(issued.text)
            screen.step(ESC, "Last used")
            screen.step(ENTER, "What it may do")
            screen.step(DOWN * 2 + ENTER, "Revoke this token?")
            screen.step(ESC, "What it may do")
            assert len(store.list()) == 1
            screen.step(ENTER, "Revoke this token?")
            screen.step("yes" + ENTER, "Tablet was revoked.")
            assert store.list() == []
        screen.press(ESC)

    drive(monkeypatch, tmp_path, act, open_page=AuthorizationPage(store, color=False).show)


def test_an_unreadable_token_store_has_a_way_back(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    folder = tmp_path / ".legion/service"
    folder.mkdir(parents=True)
    (folder / "dashboard.sqlite").write_text("not a database", encoding="utf-8")
    with terminal(monkeypatch, ESC, columns=100) as output:
        AuthorizationPage(TokenStore(tmp_path), color=False).show()
    assert UNAVAILABLE in output.getvalue()


def test_the_token_is_reachable_in_a_narrow_terminal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    size = [100, 60]

    def act(screen: Screen) -> None:
        screen.step(ENTER, "required")
        screen.step(ENTER, "Name")
        screen.step("Phone" + ENTER, "Create")
        screen.step(DOWN + ENTER, "Waiting for the first sign-in")
        size[:] = [30, 8]
        scroll_to(screen, size, lambda text: _KEY.search(text) is not None, "the whole token")
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, act, size=size, open_page=AuthorizationPage(TokenStore(tmp_path), color=False).show)
