import os
from contextlib import suppress
from typing import TextIO

import click

no_color_option = click.option("--no-color", is_flag=True, help="Print without color.")
width_option = click.option("--width", type=click.IntRange(min=1), help="Set the width of the default table in columns.")


def terminal_width(output: TextIO) -> int | None:
    if output.isatty():
        with suppress(OSError, ValueError):
            return os.get_terminal_size(output.fileno()).columns or None
    return None


def color_enabled(output: TextIO, *, no_color: bool) -> bool:
    return output.isatty() and not no_color and "NO_COLOR" not in os.environ
