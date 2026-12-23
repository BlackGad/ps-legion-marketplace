import sys
from collections.abc import Callable
from concurrent.futures import Future
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from click import ClickException

from legion.cli._output_options import color_enabled
from legion.cli._report_output import ReportOutput
from legion.cli.reports._guardians import GuardiansReport
from legion.cli.reports._limits import LimitsReport
from legion.cli.reports._report import Report
from legion.cli.reports._sessions import SessionsReport
from legion.cli.reports._status import StatusReport
from legion.cli._session_view import SESSION_COLUMNS, session_cells
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page, discard_terminal_input
from legion.core._output import error_line
from legion.core._session_row import SessionRow

RECENT = 5


class LaunchRefused(ClickException):
    pass


def _session_group(sessions: list[SessionRow], launch: Callable[[str], None], *, show_empty: bool) -> ActionGroup[None]:
    now = datetime.now(UTC)
    actions = []
    for session in sessions:
        short_id, *details = session_cells(session, now)
        actions.append(Action(session.id, short_id, partial(launch, session.id), details, enter="Continue"))
    return ActionGroup(actions, "Sessions", SESSION_COLUMNS, empty="No sessions yet." if show_empty else "", compact_columns=[0, 2, 4])


def start_page(repo: Path, home: Path, command: str, *, no_color: bool, launch: Callable[[str | None], int | None]) -> int:
    color = color_enabled(sys.stdout, no_color=no_color)
    pending: dict[str, Future[View]] = {}
    selected = ""
    show_all = False
    message = ""
    code = None

    def run_session(identity: str | None) -> None:
        nonlocal code, message, selected
        selected = identity or "new"
        discard_terminal_input()
        try:
            code = launch(identity)
        except LaunchRefused as error:
            message = error.format_message()

    def open_all() -> None:
        nonlocal show_all, selected
        show_all = True
        selected = ""

    def open_report(name: str, report: Report) -> None:
        nonlocal selected
        selected = name
        existing = pending.get(name)
        page = Page(View([Section(name)]), color=color)
        pending[name] = page.show(partial(ReportOutput.page_view, report), pending=existing if existing is not None and not existing.done() else None)

    def report_action(name: str, report: Report) -> Action[None]:
        return Action(name, Cell(name), partial(open_report, name, report), enter="Open")

    reports = ActionGroup(
        [
            report_action("Guardians", GuardiansReport(home, command)),
            report_action("Limits", LimitsReport(home, command=command)),
            report_action("Status", StatusReport(repo, home, command)),
        ],
        "Legion views",
    )
    sessions = SessionsReport(home, command)
    while code is None:
        reading = sessions.read()
        heading = "All sessions" if show_all else "Legion"
        notes: list[str | Cell] = [Cell(message, role="danger")] if message else []
        notes.extend(reading.warnings[:1])
        if len(reading.warnings) > 1:
            notes.append(f"{len(reading.warnings) - 1} more: {command} session list")
        view = View([Section(heading), Lines(notes)])
        groups = [_session_group(reading.data if show_all else reading.data[:RECENT], run_session, show_empty=not reading.warnings)]
        if not show_all:
            groups.insert(0, ActionGroup([Action("new", Cell("New session", role="add"), partial(run_session, None), enter="Open")]))
            if len(reading.data) > RECENT:
                groups.append(ActionGroup([Action("all", Cell("Show all", role="side"), open_all, enter="Open")]))
            groups.append(reports)
        action = Page(view, groups, color=color).choose(first=not show_all, selected=selected)
        message = ""
        if action is not None:
            action()
        elif show_all:
            show_all = False
            selected = "all"
        else:
            return 0
    return code


def launch_selected(
    selected: str | None,
    repo: Path,
    home: Path,
    *,
    owner_command: str,
    no_color: bool,
    account: str | None,
    guardian: str | None,
    tool: str | None,
    channels: tuple[str, ...],
    no_channel: bool,
    arguments: tuple[str, ...],
    pair: str | None,
    kind: str | None,
    interactive_page: bool,
) -> int | None:
    from legion.cli._launch_prompt import confirm_setup
    from legion.cli._new_session_page import launch
    from legion.core._settings_io import SettingsError
    from legion.services.accounts._accounts import AccountError
    from legion.services.accounts._launchers import LauncherError
    from legion.services.channels import _overseer
    from legion.services.channels._channel import ChannelError
    from legion.services.repository._repository import RepositoryError

    started = False

    def mark_started() -> None:
        nonlocal started
        started = True

    try:
        if selected is not None:
            _overseer.check_launch_options(channels=channels, no_channel=no_channel, pair=pair, kind=kind)
            return _overseer.continue_session(
                home,
                selected,
                after_start=mark_started,
                confirm_setup=partial(confirm_setup, retry=False) if sys.stdin.isatty() else None,
                channels=channels,
                no_channel=no_channel,
                arguments=arguments,
            )

        return launch(
            repo,
            home,
            owner_command=owner_command,
            no_color=no_color,
            account=account,
            guardian=guardian,
            tool=tool,
            channels=channels,
            no_channel=no_channel,
            arguments=arguments,
            pair=pair,
            kind=kind,
            first=not interactive_page,
            after_start=mark_started,
        )
    except (AccountError, ChannelError, LauncherError, RepositoryError, SettingsError, _overseer.OverseerError, OSError, ValueError) as error:
        refusal = LaunchRefused if interactive_page and not started else ClickException
        raise refusal(error_line(str(error)).removeprefix("Error: ")) from None
