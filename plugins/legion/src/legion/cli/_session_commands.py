import click

from legion.cli._command_context import command_stores, owner_hint, select_home
from legion.cli._report_command import report_options, show_report


@click.group(help="See and rename your sessions")
def session() -> None:
    pass


@session.command("list", help="List sessions by last use, with pinned sessions first")
@report_options("Print session rows as JSON.")
def session_list(context: click.Context, as_json: bool, no_color: bool, width: int | None) -> None:
    from legion.cli.reports._sessions import SessionsReport

    select_home(context, as_json=as_json)
    stores = command_stores(context)

    report = SessionsReport(stores, owner_hint(context))
    show_report(context, report, as_json, no_color, width)


@session.command("rename", help="Give a session a title")
@click.argument("short_id")
@click.argument("title")
@click.pass_context
def session_rename(context: click.Context, short_id: str, title: str) -> None:
    select_home(context)
    stores = command_stores(context)

    try:
        renamed = stores.sessions.rename_session(short_id, title, list_command=f"{owner_hint(context)} session list")
    except (OSError, ValueError) as error:
        raise click.ClickException(str(error)) from None
    click.echo(f"Renamed session {renamed.id}." if renamed else "skip: session title (already done)")
