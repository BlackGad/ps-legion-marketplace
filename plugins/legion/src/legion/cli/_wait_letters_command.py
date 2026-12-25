import os
import sys
from contextlib import suppress

import click

from legion.core._home import checked_home, legion_home
from legion.core._launch_record import (
    LAUNCH_ID,
    hook_rule,
    is_member,
    read_guardian_launch,
)
from legion.hook._hook import accepts_thread, session_input


@click.command("_wait-letters", hidden=True)
@click.pass_context
def wait_letters_command(context: click.Context) -> None:
    if is_member(os.environ) or not (launch_id := os.environ.get(LAUNCH_ID)):
        return
    with suppress(OSError, ValueError):
        home = legion_home(checked_home(context.meta["explicit_home"]))
        launch = read_guardian_launch(home, launch_id)
        if launch is None or not launch.call_id or not launch.conversation_id:
            return

        event = session_input(sys.stdin)
        rule = hook_rule(launch.tool, "threadEvidence")
        if rule and not accepts_thread(launch, event, event.get(rule[2])):
            return

        from legion.core._letter_notice import LETTER_POINTER
        from legion.hook._letter_waiter import LetterWaiter

        if LetterWaiter(home, launch).wait():
            click.echo(LETTER_POINTER, err=True)
            context.exit(2)
