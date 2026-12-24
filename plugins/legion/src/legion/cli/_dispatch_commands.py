import math

import click

from legion.cli._command_context import command_stores


def _finite_seconds(_context: click.Context, _parameter: click.Parameter, value: float | None) -> float | None:
    if value is not None and not math.isfinite(value):
        raise click.BadParameter("must be a finite number of seconds")
    return value


@click.command("wait", hidden=True, help="Wait for a dispatched member and print its result")
@click.argument("dispatch_id")
@click.option("--timeout", type=click.FloatRange(min=0), callback=_finite_seconds, help="stop waiting after this many seconds")
@click.pass_context
def wait_command(context: click.Context, dispatch_id: str, timeout: float | None) -> None:
    from legion.services.dispatch import DispatchError, wait

    try:
        result = wait(context.meta["session_home"], dispatch_id, timeout)
    except (DispatchError, OSError, ValueError) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(2)
    for line in result.lines:
        click.echo(line, err=result.code == 2)
    context.exit(result.code)


@click.command("forget-container", hidden=True, help="Clear pending cleanup for a dispatch whose Docker engine is permanently gone")
@click.argument("dispatch_id")
@click.option("--engine-gone", is_flag=True, required=True, expose_value=False, help="Confirm that the recorded engine and its containers are permanently gone.")
@click.pass_context
def forget_container_command(context: click.Context, dispatch_id: str) -> None:
    from legion.services.dispatch._journal import DispatchError, forget_container

    try:
        click.echo(forget_container(context.meta["session_home"], dispatch_id))
    except (DispatchError, OSError, ValueError) as error:
        raise click.ClickException(str(error)) from error


@click.command("_dispatch-run", hidden=True)
@click.argument("dispatch_id")
@click.pass_context
def dispatch_runner(context: click.Context, dispatch_id: str) -> None:
    import psutil

    from legion.services.dispatch import DispatchError, run_dispatch

    sessions = command_stores(context).sessions

    try:
        context.exit(run_dispatch(sessions, dispatch_id))
    except (DispatchError, OSError, ValueError, psutil.Error) as error:
        click.echo(" ".join(str(error).split()), err=True)
        context.exit(1)
