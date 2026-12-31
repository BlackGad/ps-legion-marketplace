from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import Literal

import pytest
from legion.reports._guardian_view import guardian_view
from legion.reports._limits_view import limits_view
from legion.reports._name_cells import account_cell, account_tools
from legion.console import (
    Cell,
    Facts,
    Lines,
    ListPiece,
    Problem,
    Renderer,
    Section,
    Table,
    View,
)
from legion.core._settings_models import ToolDescriptor
from legion.console._box_drawing import paint_box
from legion.core._validate import load_descriptors, load_tool_descriptor
from legion.services.guardians._guardian_row import GuardianRow
from legion.services.limits import AccountLimits
from legion.services.limits._models import LimitRow
from rich import console as rich_console
from rich.cells import cell_len
from rich.text import Text


@pytest.mark.parametrize("width", [40, 80])
def test_guardian_duties_keep_part_of_a_long_first_word(width: int) -> None:
    duties = ["https://example.com/a/link/without/spaces/" * 2, "レビューを毎週確認する" * 4, "reviewer"]
    guardian = GuardianRow(id="river", name="River", duties=duties, last_activity=None, problem=None)
    output = StringIO()

    Renderer(width=width).write(guardian_view([guardian]), output)

    assert "• https://" in output.getvalue()
    assert "• レビュー" in output.getvalue()
    assert "• reviewer" in output.getvalue()


def test_limits_align_shared_accounts_and_show_a_date_for_a_distant_reset() -> None:
    now = datetime(2027, 1, 1, 12, tzinfo=UTC)
    reset = now + timedelta(days=8)
    limits = AccountLimits(
        account="codex-a",
        tool="codex",
        running=0,
        state="current",
        pool=["codex-a", "codex-box"],
        rows=[LimitRow(window="7d", used="12%", reset_at=reset), LimitRow(window="paid", used="11%")],
    )
    output = StringIO()

    Renderer(width=110).write(limits_view([limits], now=now), output)

    lines = output.getvalue().splitlines()
    heading = next(i for i, line in enumerate(lines) if "❯ Codex" in line)
    assert "codex-box" in lines[heading + 2]
    local = reset.astimezone()
    assert f"in  8 days {local:%a} {local.day} {local:%b}" in lines[heading + 1]
    assert lines[heading].index("89%") == lines[1].index("Paid")


def test_shipped_tools_supply_both_account_colors() -> None:
    tools = load_descriptors()
    assert tools
    for tool in tools:
        assert tool.account_color, tool.id
        assert tool.account_color_16, tool.id


@pytest.mark.parametrize(("field", "depth", "bad"), [("accountColor", "truecolor", "#broke"), ("accountColor16", "standard", [])])
def test_invalid_account_color_keeps_the_tool_and_names_it(field: str, depth: Literal["truecolor", "standard"], bad: object) -> None:
    shipped = load_tool_descriptor("codex")
    assert shipped is not None
    data = shipped.model_dump(by_alias=True, exclude_unset=True)
    data[field] = bad

    tool = ToolDescriptor.model_validate(data)
    drawn = Renderer(color=True, screen_colors=depth).inline([account_cell("sample", tool.id, tool)])

    assert tool.command == shipped.command
    assert drawn == "● Codex sample"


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


def test_painted_box_keeps_colours_and_clears_a_split_wide_glyph() -> None:
    line = Text.assemble(("a界", "red"), "b", ("あç", "blue"))
    lines = [Text("above"), line, Text("below")]
    paint_box(lines, [Text("新", "green")], 1, 2, 3)

    assert [line.plain for line in lines] == ["above", "a 新  ç", "below"]
    assert lines[1].cell_len == line.cell_len
    assert [(span.start, span.end, span.style) for span in lines[1].spans] == [(0, 1, "red"), (2, 3, "green"), (5, 6, "blue")]


@pytest.mark.parametrize(
    ("term", "colorterm", "account_style"),
    [
        ("xterm-256color", "truecolor", "\x1b[38;2;91;141;239m"),
        ("xterm-256color", "", "\x1b[38;5;"),
        ("xterm", "", "\x1b[94m"),
        ("dumb", "", ""),
    ],
)
def test_renderer_uses_tool_colour_or_tool_name(monkeypatch: pytest.MonkeyPatch, term: str, colorterm: str, account_style: str) -> None:
    monkeypatch.setattr(rich_console, "WINDOWS", False)
    monkeypatch.setenv("TERM", term)
    monkeypatch.setenv("COLORTERM", colorterm)
    monkeypatch.delenv("NO_COLOR", raising=False)
    output = StringIO()
    view = View([Table(["Account"], [[[account_cell("sample", "codex", account_tools(["codex"]).get("codex"))]]])], note="Read at 12:00")

    Renderer(color=True).write(view, output)

    drawn = output.getvalue()
    if account_style:
        row = next(line for line in drawn.splitlines() if "sample" in line)
        assert account_style in row
        assert "● sample" in row
    else:
        assert "\x1b" not in drawn
        assert "Codex sample" in drawn


def test_renderer_keeps_limit_colors_in_a_16_color_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rich_console, "WINDOWS", False)
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("COLORTERM", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    output = StringIO()
    view = View([Table(["Low", "Empty"], [[[Cell("18%", role="low"), Cell("0%", role="empty")]]])])

    Renderer(color=True).write(view, output)

    assert "\x1b[33m18%\x1b[0m" in output.getvalue()
    assert "\x1b[91m0%\x1b[0m" in output.getvalue()


@pytest.mark.parametrize(("width", "header"), [(25, "◆ L E G I O N " + "═" * 11), (12, "◆ LEGION")])
def test_renderer_fits_the_first_page_header(width: int, header: str) -> None:
    output = StringIO()
    Renderer(width=width).write(View([], header=True), output)
    assert output.getvalue().splitlines() == [header]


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
    view = View([Section("界"), Facts({"Name": "Reading the guide"}), Section("Next"), ListPiece([], [[Cell("Open the guide")]])])

    Renderer(width=width).write(view, output, screen=True)

    lines = output.getvalue().splitlines()
    edge = width if width is not None else cell_len("Name  Reading the guide")
    assert lines[0] == "界 " + "─" * (edge - 3)
    assert lines[-3:] == ["Next " + "─" * (edge - 5), "", "Open the guide"]
