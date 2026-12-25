import os
from contextlib import suppress

import click

from legion.core._home import checked_home, legion_home
from legion.core._launch_record import LAUNCH_ID, is_member, read_guardian_launch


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

        import asyncio

        from legion.core._letter_notice import LETTER_POINTER
        from legion.hook._letter_waiter import LetterWaiter
        from legion.host._service_folder import ServiceFolder

        if asyncio.run(LetterWaiter(ServiceFolder(home), launch.call_id).wait()):
            click.echo(LETTER_POINTER, err=True)
            context.exit(2)
