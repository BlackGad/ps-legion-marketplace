from pathlib import Path

import pytest
from cli_runner import run, terminal
from legion.console import (
    Action,
    Cell,
    Page,
    Section,
    View,
)


def test_arrow_keys_select_a_guardian(monkeypatch: pytest.MonkeyPatch) -> None:
    page = Page(View([Section("New session")]), [[Action("river", Cell("River")), Action("cedar", Cell("Cedar"))]])
    with terminal(monkeypatch, "\x1b[B\r") as screen:
        assert page.choose(first=True) == "cedar"
    assert "\x1b[?1049l" in screen.getvalue()


def test_long_account_list_keeps_the_pointer_and_keys_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    actions = [Action(f"account-{index:02}", Cell(f"Account {index:02}", role="account")) for index in range(24)]
    page = Page(View([Section("New session")]), [actions])
    with terminal(monkeypatch, "\r", columns=40, rows=9) as screen:
        assert page.choose(first=False, selected="account-20") == "account-20"
    output = screen.getvalue()
    assert "❯ Account 20" in output
    assert "Account 00" not in output
    assert "Enter Select" in output
    assert "Ctrl+C Cancel" in output


@pytest.mark.parametrize("stop", ["back", "exit", "esc", "interrupt", "error"])
def test_leaving_restores_the_terminal(monkeypatch: pytest.MonkeyPatch, stop: str) -> None:
    page = Page(View([Section("New session")]), [[Action("river", Cell("River"))]])
    keys = {"back": "\x1b", "exit": "\x1b[A\r", "esc": "\x1b\r", "interrupt": "\x03", "error": "\r"}

    def fail(_value: str) -> None:
        raise RuntimeError("fixture error")

    with terminal(monkeypatch, keys[stop]) as screen:
        if stop == "error":
            with pytest.raises(RuntimeError, match="fixture error"):
                page.read(validate=fail)
        elif stop == "interrupt":
            with pytest.raises(KeyboardInterrupt):
                page.choose(first=True)
        else:
            assert page.choose(first=stop != "back") is None
    output = screen.getvalue()
    assert output.count("\x1b[?1049h") == output.count("\x1b[?1049l") == 1
    assert output.rfind("\x1b[?25h") > output.rfind("\x1b[?25l")
    if stop == "esc":
        assert "Leave Legion?" in output


def test_escape_stays_on_the_first_page_when_leaving_is_declined(monkeypatch: pytest.MonkeyPatch) -> None:
    page = Page(View([Section("New session")]), [[Action("river", Cell("River"))]])
    with terminal(monkeypatch, "\x1b\x1b\r"):
        assert page.choose(first=True) == "river"


def test_no_account_page_names_the_add_command_without_writing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    home = tmp_path / "empty"
    with terminal(monkeypatch, "\r") as screen:
        assert run(["--home", str(home)]) == 0
    assert "No accounts yet." in screen.getvalue()
    assert "account add" in screen.getvalue()
    assert not home.exists()
