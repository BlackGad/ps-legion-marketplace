from concurrent.futures import ThreadPoolExecutor
from typing import cast

import pytest
from cli_runner import terminal
from legion.console._cell import Cell
from legion.console._text_page import TextPage
from prompt_toolkit.application import get_app_session
from prompt_toolkit.input import PipeInput
from waiting import eventually


@pytest.mark.parametrize(
    ("keys", "expected"),
    [
        ("\x1b", None),
        ("\rnew\x03\r", "old\nnew"),
        ("x\x03\x1b[B\r", None),
        ("x\x7f\x1b", None),
        ("r\x03\x1b[B\x1b[B\rp\x03\r", "oldrp"),
        ("\x1b[200~first\nsecond\x1b[201~\x03\r", "oldfirst\nsecond"),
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
                pipe.send_text("x\x03\r")
                eventually(lambda: "Shorten the text to 3 characters before saving." in screen.getvalue(), "length error appeared", timeout=5)
                pipe.send_text("\x7f\x7f\x7f!\x03\r")
            except BaseException:
                pipe.send_text("\x03\x03")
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


def test_reopened_draft_can_be_saved_with_the_refusal_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, None) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def finish() -> None:
            try:
                eventually(lambda: "Text changed meanwhile." in screen.getvalue(), "refusal appeared", timeout=5)
                pipe.send_text("\x1b")
                eventually(lambda: "Save the changes?" in screen.getvalue(), "save question appeared", timeout=5)
                pipe.send_text("\r")
            except BaseException:
                pipe.send_text("\x03\x03")
                raise

        result = driver.submit(finish)
        assert TextPage("Notes", "Applies everywhere.", "old").edit(draft="my draft", message="Text changed meanwhile.") == "my draft"
        result.result()


def test_alt_enter_does_not_choose_save(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, "x\x1b\r\x03\x1b[B\r") as screen:
        assert TextPage("Notes", "Applies everywhere.", "old").edit() is None
    assert "Save the changes?" in screen.getvalue()


def test_save_question_uses_page_colours_below_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    title = [Cell("River", role="guardian"), Cell(" · Character", role="section")]
    with terminal(monkeypatch, None, columns=40, color=True) as screen, ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)

        def finish() -> None:
            try:
                eventually(lambda: "Examine the work." in screen.getvalue(), "draft appeared", timeout=5)
                pipe.send_text("\x1b")
                eventually(lambda: "Continue editing" in screen.getvalue(), "save choices appeared", timeout=5)
                output = screen.getvalue()
                assert output.index("Examine the work.") < output.index("Save the changes?") < output.index("Continue editing")
                assert "38;2;226;156;210" in output  # Guardian
                assert "38;2;0;202;221" in output  # Section
                assert "38;2;245;165;36" in output  # Question and pointer
                assert "48;2;20;35;52" in output  # Selected row
                assert "38;2;240;100;116" in output  # Discard
                assert "38;2;142;197;255" in output  # Action
                pipe.send_text("\r")
            except BaseException:
                pipe.send_text("\x03\x03")
                raise

        result = driver.submit(finish)
        assert TextPage(title, "How River speaks.", "old", color=True).edit(draft="Examine the work.") == "Examine the work."
        result.result()


def test_save_choices_fit_a_window_shorter_than_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, "x\x03\x1b[B\r", columns=22, rows=3) as screen:
        assert TextPage("Notes", "Applies everywhere.", "old\n" * 12).edit() is None
    output = screen.getvalue()
    assert "Save" in output
    assert "Discard" in output
    assert "Continue editing" in output


@pytest.mark.parametrize(("text", "height"), [("one", 3), ("one\ntwo\nthree\nfour\nfive", 5)])
def test_box_grows_with_the_text_and_the_explanation_wraps(monkeypatch: pytest.MonkeyPatch, text: str, height: int) -> None:
    with terminal(monkeypatch, "\x1b", columns=30, rows=15) as screen:
        assert TextPage("Notes", "Explain what this text adds to the work.", text).edit() is None
    output = screen.getvalue()
    first_frame = output[output.index("┌") : output.index("└")]
    assert first_frame.count("│") == height * 2
    assert "the work." in output[: output.index("┌")]
