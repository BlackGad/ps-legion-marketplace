import os
import sys

import click


@click.command("_turn-end", hidden=True, help="Answer a turn-end hook from its JSON on standard input")
@click.pass_context
def turn_end_command(context: click.Context) -> None:
    from legion.hook._turn_end import turn_end

    text = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace")
    click.echo(turn_end(text, context.meta["session_home"], os.environ))
