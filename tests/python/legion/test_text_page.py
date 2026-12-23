from concurrent.futures import ThreadPoolExecutor
from typing import cast

import pytest
from cli_runner import terminal
from legion.console._text_page import TextPage
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from waiting import eventually


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        ("\x1b", None),
        ("\rnew\x1b\r", "old\nnew"),
        ("x\x1b\x1b[B\r", None),
        ("x\x7f\x1b", None),
        ("r\x1b\x1b[B\x1b[B\rp\x1b\r", "oldrp"),
        ("\x1b[200~first\nsecond\x1b[201~\x1b\r", "oldfirst\nsecond"),
    ],
)
def test_text_page_edits_and_finishes(monkeypatch: pytest.MonkeyPatch, keys: str, expected: str | None) -> None:
    with terminal(monkeypatch, keys) as screen:
        assert TextPage("River · Character", "How River speaks.", "old").edit() == expected
    output = screen.getvalue()
    assert "River · Character" in output
    assert "How River speaks." in output
    assert "New line" in output
    assert "Finish" in output
    assert ("Continue editing" in output) == (keys not in ("\x1b", "x\x7f\x1b"))


def test_over_limit_save_keeps_the_edit(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, None) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def finish() -> None:
            try:
                eventually(lambda: "4 of 3" in screen.getvalue(), "character count appeared", timeout=5)
                pipe.send_text("x\x1b\r")
                eventually(lambda: "Shorten the text to 3 characters before saving." in screen.getvalue(), "length error appeared", timeout=5)
                pipe.send_text("\x7f\x7f\x7f!\x1b\r")
            except BaseException:
                pipe.send_text("\x03")
                raise

        result = driver.submit(finish)
        assert TextPage("Duty", "Describe the work.", "abcd", limit=3).edit() == "ab!"
        result.result()


def test_long_text_wraps_and_scrolls_inside_the_box(monkeypatch: pytest.MonkeyPatch) -> None:
    text = "\n".join(["Scroll to the beginning", *["middle line"] * 15, "0123456789" * 5])
    with terminal(monkeypatch, None, columns=28, rows=9) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def scroll() -> None:
            try:
                eventually(lambda: "0123456789" in screen.getvalue(), "end of long text appeared", timeout=5)
                assert "0123456789" * 3 not in screen.getvalue()
                assert "Scroll to the beginning" not in screen.getvalue()
                pipe.send_text("\x1b[A" * 25)
                eventually(lambda: "Scroll to the begin" in screen.getvalue(), "start of long text appeared", timeout=5)
            finally:
                pipe.send_text("\x1b")

        result = driver.submit(scroll)
        assert TextPage("Notes", "Applies everywhere.", text).edit() is None
        result.result()
        assert "Applies everywhere." in screen.getvalue()


def test_short_page_keeps_the_count_and_keys_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, "\x1b", columns=64, rows=7) as screen:
        assert TextPage("Duty", "Describe the work.", "abcd", limit=3).edit() is None
    output = screen.getvalue()
    assert "4 of 3" in output
    assert "[Enter] New line" in output
    assert "[Esc] Finish" in output
