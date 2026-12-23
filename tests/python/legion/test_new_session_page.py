from functools import partial
from pathlib import Path

import pytest
from cli_runner import run, terminal
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page


@pytest.mark.parametrize("keys", ["\x1b[B\r", "\x1b[B\x1b\x1b\r"])
def test_arrow_keys_keep_the_guardian_selected(monkeypatch: pytest.MonkeyPatch, keys: str) -> None:
    page = Page(View([Section("New session")]), [ActionGroup([Action("river", Cell("River"), lambda: "river"), Action("cedar", Cell("Cedar"), lambda: "cedar")])])
    with terminal(monkeypatch, keys) as screen:
        action = page.choose(first=True)
        assert action is not None
        assert action() == "cedar"
    assert "\x1b[?1049l" in screen.getvalue()


def test_choice_keeps_its_id_when_an_entry_is_added_above_it(monkeypatch: pytest.MonkeyPatch) -> None:
    river = Action("river", Cell("River", role="guardian", below=[Cell(" Review changes", mark="bullet")]), lambda: "river")
    stone = Action("stone", Cell("Stone"), lambda: "stone")
    with terminal(monkeypatch, "\r"):
        chosen = Page(View([Section("Guardians")]), [ActionGroup([river])]).choose(first=False)
        assert chosen is not None
        selected = chosen()
        assert selected == "river"
    page = Page(View([Section("Guardians")]), [ActionGroup([stone, river])])
    with terminal(monkeypatch, "\r") as screen:
        chosen = page.choose(first=False, selected=selected)
        assert chosen is not None
        assert chosen() == "river"
    assert "❯ River" in screen.getvalue()
    assert "• Review changes" in screen.getvalue()


def test_selected_entry_keeps_its_colors_and_highlights_each_line(monkeypatch: pytest.MonkeyPatch) -> None:
    river = Cell("River", role="guardian", below=[Cell("Review changes", role="id")])
    page = Page(View([Section("Guardians")]), [ActionGroup([Action("river", river, lambda: "river")])], color=True)

    with terminal(monkeypatch, "\r", columns=40, color=True) as screen:
        assert page.choose(first=False) is not None

    output = screen.getvalue()
    assert "\x1b[0;38;2;226;156;210;48;2;20;35;52mRiver" in output
    assert "\x1b[0;38;2;111;168;220;48;2;20;35;52mReview changes" in output


def test_long_account_list_keeps_the_pointer_and_keys_visible(monkeypatch: pytest.MonkeyPatch) -> None:
    actions = [Action(f"account-{index:02}", Cell(f"Account {index:02}"), partial(str, f"account-{index:02}")) for index in range(24)]
    page = Page(View([Section("New session"), Lines(["Which account?"])]), [ActionGroup(actions)])
    with terminal(monkeypatch, "\x1b[B\x1b[A\r", columns=40, rows=5) as screen:
        action = page.choose(first=False, selected="account-20")
        assert action is not None
        assert action() == "account-20"
    output = screen.getvalue()
    assert "❯ Account 20" in output
    assert "Account 00" not in output
    assert "New session" in output
    assert "Which account?" in output
    assert "[Enter] Select" in output
    assert "[Ctrl+C] Cancel" not in output


@pytest.mark.parametrize("stop", ["back", "exit", "esc", "interrupt", "error"])
def test_leaving_restores_the_terminal(monkeypatch: pytest.MonkeyPatch, stop: str) -> None:
    page = Page(View([Section("New session")]), [ActionGroup([Action("river", Cell("River"), lambda: "river")])])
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
    assert output.count("\x1b[?1049h") == output.count("\x1b[?1049l") == (2 if stop == "esc" else 1)
    assert output.rfind("\x1b[?25h") > output.rfind("\x1b[?25l")
    if stop == "esc":
        assert "Leave Legion?" in output


def test_left_arrow_still_moves_within_the_text_field(monkeypatch: pytest.MonkeyPatch) -> None:
    page = Page(View([Section("Guardian name")]))
    with terminal(monkeypatch, "Rv\x1b[Di\r"):
        assert page.read(first=True) == "Riv"


def test_escape_then_enter_leaves_the_first_text_field(monkeypatch: pytest.MonkeyPatch) -> None:
    page = Page(View([Section("Guardian name")]))
    with terminal(monkeypatch, "\x1b\r") as screen:
        assert page.read(first=True) is None
    assert "Leave Legion?" in screen.getvalue()


def test_no_account_page_names_the_add_command_without_writing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    home = tmp_path / "empty"
    with terminal(monkeypatch, "\r\x1b\x1b[A\r") as screen:
        assert run(["--home", str(home)]) == 0
    assert "No accounts yet." in screen.getvalue()
    assert "account add" in screen.getvalue()
    assert capsys.readouterr().err.count("account add") == 1
    assert not home.exists()


@pytest.mark.parametrize("key", ["x", "X"])
def test_the_selected_rows_shortcut_is_displayed_in_capitals_and_accepts_both_cases(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    row = Action(
        "river",
        Cell("River"),
        lambda: "open",
        enter="Open",
        shortcuts=[Action("delete", Cell("Delete", role="danger"), lambda: "delete", key="x")],
    )
    page = Page(View([Section("Choose")]), [ActionGroup([row])])
    with terminal(monkeypatch, key) as screen:
        action = page.choose(first=False)
        assert action is not None
        assert action() == "delete"
    assert "↑/↓ Move · [Enter] Open · [X] Delete · [Esc] Back" in screen.getvalue()
