from io import StringIO

import pytest
from rich import console as rich_console
from rich.cells import cell_len

from legion.console import (
    Cell,
    Facts,
    Lines,
    Problem,
    Renderer,
    Section,
    Table,
    View,
)


def test_renderer_keeps_wide_letters_in_an_indented_list_at_two_columns() -> None:
    output = StringIO()
    Renderer(width=2).write(View([Lines(["    界あ"])]), output)
    assert output.getvalue().splitlines() == ["界", "あ"]


def test_renderer_draws_literal_values_and_counts_wide_characters() -> None:
    output = StringIO()
    view = View([Table(["Name", "Value"], [[[Cell("界"), Cell("[red]x\x1b[31m\r\n\ty\u2028z\u0085w\u2029v")]]])])

    Renderer().write(view, output)

    assert output.getvalue().splitlines() == [
        "┌──────┬─────────────────────┐",
        "│ Name │ Value               │",
        "├──────┼─────────────────────┤",
        "│ 界   │ [red]x[31m  y z w v │",
        "└──────┴─────────────────────┘",
    ]


@pytest.mark.parametrize(
    ("term", "account_style", "border_style"),
    [
        ("xterm-256color", "\x1b[38;5;114m", "\x1b[38;5;249m"),
        ("xterm", "\x1b[32m", "\x1b[37m"),
        ("dumb", "", ""),
    ],
)
def test_renderer_draws_account_names_in_green(monkeypatch: pytest.MonkeyPatch, term: str, account_style: str, border_style: str) -> None:
    monkeypatch.setattr(rich_console, "WINDOWS", False)
    monkeypatch.setenv("TERM", term)
    monkeypatch.delenv("COLORTERM", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    output = StringIO()
    view = View([Table(["Account"], [[[Cell("codex-a", role="account")]]])], note="Read at 12:00")

    Renderer(color=True).write(view, output)

    drawn = output.getvalue()
    if account_style:
        assert f"{account_style}codex-a\x1b[0m" in drawn
        assert f"{border_style}┌" in drawn
        assert f"{border_style}Read at 12:00\x1b[0m" in drawn
    else:
        assert "\x1b" not in drawn


def test_renderer_keeps_limit_colors_in_a_16_color_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rich_console, "WINDOWS", False)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("COLORTERM", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    output = StringIO()
    view = View([Table(["Low", "Empty"], [[[Cell("18%", role="low"), Cell("0%", role="empty")]]])])

    Renderer(color=True).write(view, output)

    assert "\x1b[33m18%\x1b[0m" in output.getvalue()
    assert "\x1b[31m0%\x1b[0m" in output.getvalue()


@pytest.mark.parametrize(
    ("width", "expected"),
    [
        (30, ["codex-a", "   5 hours  88%", "   週       73%", "   Paid     12 credits"]),
        (16, ["codex-a", "   5 hours  88%", "   週       73%", "   Paid", "      12 credits"]),
    ],
)
def test_renderer_aligns_stacked_values_and_wraps_long_lines(width: int, expected: list[str]) -> None:
    output = StringIO()
    view = View([Table(["Account", "5 hours", "週", "Paid"], [[[Cell("codex-a"), Cell("88%"), Cell("73%"), Cell("12 credits")]]])])

    Renderer(width=width).write(view, output)

    assert output.getvalue().splitlines() == expected


def test_renderer_indents_wrapped_facts_and_separates_problems() -> None:
    output = StringIO()
    view = View([Section("Status"), Facts({"Knowledge hub": "missing: ~/.legion/knowledge"}), Problem("First problem.", "First fix."), Problem("Second problem.", "Second fix.")])

    Renderer(width=22).write(view, output)

    assert output.getvalue().splitlines() == [
        "Status " + "─" * 15,
        "",
        "Knowledge hub",
        "   missing:",
        "   ~/.legion/knowledge",
        "First problem.",
        "Fix: First fix.",
        "",
        "Second problem.",
        "Fix: Second fix.",
    ]


@pytest.mark.parametrize("width", [None, 40])
def test_renderer_extends_headings_to_the_output_width(width: int | None) -> None:
    output = StringIO()
    view = View([Section("界"), Facts({"Name": "Reading the guide"}), Section("Next")])

    Renderer(width=width).write(view, output)

    lines = output.getvalue().splitlines()
    edge = width if width is not None else cell_len("Name  Reading the guide")
    assert lines[0] == "界 " + "─" * (edge - 3)
    assert lines[-1] == "Next " + "─" * (edge - 5)
