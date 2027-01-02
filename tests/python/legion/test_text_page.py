import sys
from asyncio import BaseEventLoop
from concurrent.futures import ThreadPoolExecutor
from ctypes.wintypes import HANDLE
from functools import partialmethod
from threading import Event
from typing import cast

import pytest
from cli_runner import terminal
from legion.console._cell import Cell
from legion.console._page import Page
from legion.console._text_page import TextPage
from legion.console._view import View
from prompt_toolkit.application import Application, get_app_session
from prompt_toolkit.input import PipeInput
from prompt_toolkit.input.typeahead import store_typeahead
from waiting import WaitTimeoutError, eventually


@pytest.mark.skipif(sys.platform != "win32", reason="requires prompt_toolkit's Windows input waiter")
@pytest.mark.parametrize(("key", "error"), [("\r", None), ("\x03", KeyboardInterrupt), ("\r", RuntimeError)], ids=["normal", "ctrl-c", "page-error"])
def test_page_closes_with_windows_input_ready_at_executor_shutdown(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, key: str, error: type[BaseException] | None) -> None:
    from prompt_toolkit.input import win32  # noqa: PLC0415 - This module only imports on Windows.

    closing = Event()
    shutdown = BaseEventLoop.shutdown_default_executor

    def ready(handles: list[HANDLE]) -> HANDLE:
        eventually(closing.is_set, "page executor shutdown")
        return handles[1]  # Simulate input winning the wait just before detach.

    async def shutdown_with_input(loop: BaseEventLoop, timeout: float | None = None) -> None:  # noqa: ASYNC109 - Matches the asyncio API.
        loop.call_soon(closing.set)  # Runs after shutdown has marked the executor closed.
        loop.call_soon(loop.run_in_executor, None, closing.set)  # Same error from an unrelated callback.
        await shutdown(loop, timeout)

    monkeypatch.setattr(win32, "wait_for_handles", ready)
    monkeypatch.setattr(BaseEventLoop, "shutdown_default_executor", shutdown_with_input)

    def validate(_value: str) -> None:
        if error is RuntimeError:
            raise RuntimeError("Could not read the value")

    with terminal(monkeypatch, None):
        pipe = cast(PipeInput, get_app_session().input)
        pipe.send_text(key)
        store_typeahead(pipe, pipe.read_keys())  # Deliver the exit key ahead of the fake late event.
        page = Page(View([]))
        if error is None:
            assert page.read(validate=validate) == ""
        else:
            with pytest.raises(error) as caught:
                page.read(validate=validate)
            if error is RuntimeError:
                assert str(caught.value) == "Could not read the value"
                assert caught.traceback[-1].name == "validate"
    assert "RuntimeError: Executor shutdown has been called" in caplog.text
    assert "_Win32Handles.add_win32_handle.<locals>.ready" not in caplog.text


@pytest.mark.parametrize("editor", [False, True], ids=["two-escapes", "save-and-escape"])
def test_one_input_batch_closes_two_pages(monkeypatch: pytest.MonkeyPatch, editor: bool) -> None:
    with terminal(monkeypatch, None), ThreadPoolExecutor(max_workers=1) as driver:
        pipe = cast(PipeInput, get_app_session().input)
        closed = Event()

        def check_closed() -> None:
            try:
                eventually(closed.is_set, "both pages to close from the same input batch", timeout=30)
            except WaitTimeoutError:
                pipe.close()
                raise

        pipe.send_text("x\x03\r\x1b" if editor else "\x1b\x1b")
        checking = driver.submit(check_closed)
        try:
            if editor:
                assert TextPage("Notes", "Applies everywhere.", "old").edit() == "oldx"
            else:
                assert Page(View([])).read(prompt="First page: ") is None
            assert Page(View([])).read(prompt="Second page: ") is None
        finally:
            closed.set()
            checking.result()


def test_editor_passes_the_second_escape_before_later_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, None):
        pipe = cast(PipeInput, get_app_session().input)
        pipe.send_text("\x1b\x1bfresh\r")
        assert TextPage("Notes", "Applies everywhere.", "old").edit() is None
        assert Page(View([])).read(prompt="Second page: ") is None
        assert Page(View([])).read(prompt="Third page: ") == "fresh"


def test_escape_then_ctrl_c_in_one_read_dismisses_the_editor(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    # Log loop errors instead of opening Prompt Toolkit's interactive error prompt.
    monkeypatch.setattr(Application, "run", partialmethod(Application.run, set_exception_handler=False))
    monkeypatch.setattr(Application, "run_async", partialmethod(Application.run_async, set_exception_handler=False))
    with terminal(monkeypatch, None):
        pipe = cast(PipeInput, get_app_session().input)
        pipe.send_text("\x1b\x03")
        assert TextPage("Notes", "Applies everywhere.", "old").edit() is None
    assert "Return value already set" not in caplog.text


@pytest.mark.parametrize(("key", "error"), [("\r", RuntimeError), ("\x03", KeyboardInterrupt)], ids=["error", "ctrl-c"])
def test_a_failed_page_drops_its_buffered_keys(monkeypatch: pytest.MonkeyPatch, key: str, error: type[BaseException]) -> None:
    def fail(_value: str) -> None:
        raise RuntimeError("Could not read the value")

    with terminal(monkeypatch, None):
        pipe = cast(PipeInput, get_app_session().input)
        pipe.send_text(key + "leftover\x1b")
        with pytest.raises(error):
            Page(View([])).read(validate=fail, prompt="First page: ")
        pipe.send_text("fresh\r")
        assert Page(View([])).read(prompt="Second page: ") == "fresh"


def test_ctrl_c_leaving_an_unedited_text_page_drops_buffered_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    with terminal(monkeypatch, None):
        pipe = cast(PipeInput, get_app_session().input)
        pipe.send_text("\x03leftover\x1b")
        assert TextPage("Notes", "Applies everywhere.", "old").edit() is None
        pipe.send_text("fresh\r")
        assert Page(View([])).read(prompt="Second page: ") == "fresh"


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
                eventually(lambda: "4 of 3" in screen.getvalue(), "character count appeared")
                pipe.send_text("x\x03\r")
                eventually(lambda: "Shorten the text to 3 characters before saving." in screen.getvalue(), "length error appeared")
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
                eventually(lambda: "0123456789" in screen.getvalue(), "end of long text appeared")
                assert "0123456789" * 3 not in screen.getvalue()
                assert "Scroll to the beginning" not in screen.getvalue()
                pipe.send_text("\x1b[A" * 25)
                eventually(lambda: "Scroll to the begin" in screen.getvalue(), "start of long text appeared")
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
                eventually(lambda: "Examine the work" in screen.getvalue(), "editor appeared")
                pipe.send_text(".")
                eventually(lambda: "Examine the work." in screen.getvalue(), "draft appeared")
                pipe.send_text("\x1b")
                eventually(lambda: "Continue editing" in screen.getvalue(), "save choices appeared")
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
        assert TextPage(title, "How River speaks.", "Examine the work", color=True).edit() == "Examine the work."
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
