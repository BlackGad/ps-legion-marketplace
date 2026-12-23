from io import StringIO

import pytest
from rich import console as rich_console

from legion.console import (
    Cell,
    ListPiece,
    Renderer,
    Table,
    View,
)


def test_renderer_keeps_wide_letters_in_an_indented_list_at_two_columns() -> None:
    output = StringIO()
    Renderer(width=2).write(View([ListPiece.text(["    界あ"])]), output)
    assert output.getvalue().splitlines() == ["界", "あ"]


def test_renderer_draws_literal_values_and_counts_wide_characters() -> None:
    output = StringIO()
    view = View([Table(["Name", "Value"], [[[Cell("界"), Cell("[red]x\x1b[31m\u0085\n\ty\u2028z\r")]]])])

    Renderer().write(view, output)

    assert output.getvalue().splitlines() == [
        "┌──────┬──────────────┐",
        "│ Name │ Value        │",
        "├──────┼──────────────┤",
        "│ 界   │ [red]x[31myz │",
        "└──────┴──────────────┘",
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


@pytest.mark.parametrize(
    ("width", "expected"),
    [
        (30, ["codex-a", "   5 hours  88%", "   週       73%", "   Paid     12 credits"]),
        (16, ["codex-a", "   5 hours  88%", "   週       73%", "   Paid", "   12 credits"]),
    ],
)
def test_renderer_aligns_stacked_values_and_wraps_long_lines(width: int, expected: list[str]) -> None:
    output = StringIO()
    view = View([Table(["Account", "5 hours", "週", "Paid"], [[[Cell("codex-a"), Cell("88%"), Cell("73%"), Cell("12 credits")]]])])

    Renderer(width=width).write(view, output)

    assert output.getvalue().splitlines() == expected
