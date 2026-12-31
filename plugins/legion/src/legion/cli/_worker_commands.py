import sys
from pathlib import Path

import click

from legion.core._exchange_tools import EXCHANGE_TOOLS


@click.command("_remote", hidden=True, context_settings={"ignore_unknown_options": True, "help_option_names": []})
@click.argument("words", nargs=-1, type=click.UNPROCESSED)
@click.pass_context
def remote_command(context: click.Context, words: tuple[str, ...]) -> None:
    from legion.services.lifecycle._saved_path import saved_path
    from legion.services.workers._remote import main as worker_main

    home = context.meta["session_home"]
    own_bin = Path(sys.argv[0]).absolute().parent
    with saved_path(own_bin, home / ".local" / "bin", worker_home=home):
        context.exit(worker_main(words, home=home))


@click.command("_worker-apply", hidden=True)
@click.argument("tools", nargs=-1, type=click.Choice(EXCHANGE_TOOLS))
@click.option("--ref", type=click.Choice(["main"]), default=None)
@click.pass_context
def worker_apply_command(context: click.Context, tools: tuple[str, ...], ref: str | None) -> None:
    from legion.services.workers._worker_apply import apply_worker

    context.exit(apply_worker(context.meta["session_home"], tools, ref or "release"))
