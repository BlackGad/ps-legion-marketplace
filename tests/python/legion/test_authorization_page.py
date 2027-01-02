import re
from pathlib import Path
from subprocess import DEVNULL, CompletedProcess

import pytest
from legion.cli._authorization_page import AuthorizationPage
from legion.core._files import delete_file
from legion.services.dashboard._tokens import TokenRejectedError, TokenStore
from test_channel_pages import (
    DOWN,
    ENTER,
    ESC,
    Screen,
    drive,
)
from test_dashboard_tokens import STALE, UNAVAILABLE
from vt_screen import shown
from waiting import eventually


_KEY = re.compile(r"lg-[A-Za-z0-9_-]{43}")
_WAITING = "The token waits for its first sign-in."


def _screen_text(screen: Screen) -> str:
    return "\n".join(shown(screen.output.getvalue(), 100, 60))


@pytest.mark.parametrize("ending", ["used", "expired", "back", "used after back", "expired after back"])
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
    copied: list[bytes] = []
    command = "clip-fixture"
    copy_available = ending in {"used", "back"}
    monkeypatch.setattr("legion.cli._authorization_page.which", lambda _: command if copy_available else None)

    def clipboard(args: list[str], *, input: bytes, stdout: int, stderr: int, **options: object) -> CompletedProcess[bytes]:
        assert args[0] == command
        if _KEY.search(" ".join(args)):
            pytest.fail("The token must not stand in the arguments, where other programs can read it.")
        assert stdout == stderr == DEVNULL
        assert options["timeout"] == 2
        copied.append(input)
        return CompletedProcess(args, 0 if ending == "used" else 1)

    monkeypatch.setattr("legion.cli._authorization_page.subprocess.run", clipboard)
    name = "Phone" if ending != "back" else "A" * 30

    def act(screen: Screen) -> None:
        nonlocal now
        eventually(lambda: "New token" in _screen_text(screen), "the New token action")
        screen.step(ENTER, "required")
        screen.step(DOWN * 2 + ENTER, "How you recognise it")
        assert store.list() == []
        screen.step(name + ("extra" if ending == "back" else "") + ENTER, "Act in your name")
        screen.see("See the dashboard and read all letters")
        screen.step(ENTER, "Create")
        screen.step(DOWN + ENTER, "Waiting for the first sign-in")
        match = _KEY.search(screen.output.getvalue()[screen.mark :])
        assert match is not None
        keys.append(match[0])
        if copy_available:
            screen.see("Copy the token")
            screen.press(ENTER)
            eventually(lambda: bool(copied), "the clipboard command to run", timeout=5)
            label = "Copied" if ending == "used" else "Could not copy the token"
            eventually(lambda: label in _screen_text(screen), label, timeout=5)
            assert ("Copied" in _screen_text(screen)) == (ending == "used")
            exact_input = copied == [keys[0].encode("ascii")]
            assert exact_input, "The clipboard must get the exact token through standard input."
        if ending == "used":
            store.set_right(store.list()[0], "read")
            eventually(lambda: re.search(r"^ +May +read$", _screen_text(screen), re.MULTILINE), "the current right on the one-time page", timeout=6)
            assert store.check(keys[0]).right == "read"
            screen.see("Signed in")
            hidden = keys[0] not in _screen_text(screen)
            assert hidden, "The signed-in screen must clear the token."
            screen.press(ESC)
        elif ending == "expired":
            now += 600
            screen.see("Token expired.")
        else:
            screen.step(ESC, _WAITING)
            if ending == "used after back":
                assert store.check(keys[0]).right == "read and answer"
            elif ending == "expired after back":
                now += 600
            if ending != "back":
                eventually(lambda: _WAITING not in _screen_text(screen), "the old waiting note to clear", timeout=6)
        screen.see("Last used")
        screen.step(ENTER, f"Authorization / {name}")
        if ending.startswith("expired"):
            screen.see("Token expired.")
        if ending == "back":
            screen.see("If you no longer have the token")
            now += 600
            screen.see("Token expired.")
        screen.press(ESC + ESC)

    output = drive(monkeypatch, tmp_path, act, open_page=page.show)
    assert "No tokens yet." in output
    assert store.list()[0].name == name
    assert store.list()[0].state == ("connected" if ending.startswith("used") else "expired")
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
        eventually(lambda: "Tablet" in _screen_text(screen), "the Tablet token")
        screen.see("Read only looks. Answer acts in your name")
        screen.step(ENTER, "Act in your name")
        for right in ("read and answer", "read"):
            screen.step(ENTER, "Act in your name")
            eventually(lambda right=right: store.check(issued.text).right == right, f"the right {right!r}")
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
            screen.step("no" + ENTER + " Yes " + ENTER, "Waiting for the first sign-in")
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
    database = folder / "dashboard.sqlite"
    database.write_text("not a database", encoding="utf-8")

    def act(screen: Screen) -> None:
        screen.see(UNAVAILABLE)
        delete_file(database)
        screen.see("No tokens yet.")
        assert UNAVAILABLE not in "\n".join(shown(screen.output.getvalue(), 100, 60))
        screen.press(ESC)

    drive(monkeypatch, tmp_path, act, open_page=AuthorizationPage(TokenStore(tmp_path), color=False).show)


def test_the_token_is_reachable_in_a_narrow_terminal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    size = [100, 60]

    def act(screen: Screen) -> None:
        screen.step(ENTER, "required")
        screen.step(ENTER, "Name")
        screen.step("Phone" + ENTER, "Create")
        screen.step(DOWN + ENTER, "Waiting for the first sign-in")
        mark = len(screen.output.getvalue())
        size[:] = [48, 12]
        # Only a new size erases the screen. The wide page has nothing to scroll, so an earlier key is lost.
        eventually(lambda: "\x1b[J" in screen.output.getvalue()[mark:], "a narrow redraw", timeout=6)
        screen.press("\x1b[6~")
        eventually(lambda: any(_KEY.fullmatch(line) for line in shown(screen.output.getvalue(), *size)), "the unindented token on its own line", timeout=6)
        screen.press(ESC + ESC)

    drive(monkeypatch, tmp_path, act, size=size, open_page=AuthorizationPage(TokenStore(tmp_path), color=False).show)
