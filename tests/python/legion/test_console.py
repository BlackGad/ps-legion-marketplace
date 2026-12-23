from io import StringIO

from legion.console import (
    Cell,
    Renderer,
    Table,
    View,
)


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
