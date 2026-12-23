# ruff: noqa: PLC0415
# Load the launcher and report services only when their rows are selected.

import sys
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from threading import Event

from click import ClickException

from legion.cli._output_options import color_enabled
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
from legion.core._output import NO_ACCOUNTS, error_line
from legion.core._session_row import SessionRow, session_rows

RECENT = 5


class LaunchRefused(ClickException):
    pass


def _session_group(sessions: list[SessionRow]) -> ActionGroup:
    now = datetime.now(UTC)
    actions = []
    for session in sessions:
        short_id, *details = session_cells(session, now)
        if session.running:
            details[-1] = Cell(f"{details[-1].text} · running")
        actions.append(Action(session.id, short_id, details))
    return ActionGroup(actions, "Sessions", SESSION_COLUMNS, empty="No sessions yet.", compact_columns=[0, 2, 4])


def start_page(home: Path, *, no_color: bool, launch: Callable[[str | None], int | None], views: Mapping[str, Callable[[Callable[[], bool]], View]]) -> int:
    color = color_enabled(sys.stdout, no_color=no_color)
    stop = Event()
    pending: dict[str, Future[View]] = {}
    root_selection = "new"
    all_selection = ""
    show_all = False
    message = ""
    while True:
        warnings: list[str] = []
        rows = session_rows(home, warnings.append)
        heading = "All sessions" if show_all else "Legion"
        notes = [Cell(message or warnings[0], role="danger")] if message or warnings else []
        view = View([Section(heading), Lines(notes)])
        groups = [_session_group(rows if show_all else rows[:RECENT])]
        if not show_all:
            groups.insert(0, ActionGroup([Action("new", Cell("New session", role="add"))]))
            if len(rows) > RECENT:
                groups.append(ActionGroup([Action("all", Cell("Show all", role="side"))]))
            groups.append(ActionGroup([Action(name, Cell(name)) for name in views], "Legion views"))
        selected = Page(view, groups, color=color).choose(first=not show_all, selected=all_selection if show_all else root_selection)
        message = ""
        if selected is None:
            if not show_all:
                return 0
            show_all = False
            continue
        if show_all:
            all_selection = selected
        else:
            root_selection = selected
        if selected == "all":
            show_all = True
            all_selection = ""
        elif selected in views:
            existing = pending.get(selected)
            page = Page(View([Section(selected)]), color=color)
            pending[selected] = page.show(lambda read=views[selected], stopped=stop.is_set: read(stopped), pending=existing if existing is not None and not existing.done() else None)
        else:
            stop.set()
            pending.clear()
            stop = Event()
            discard_terminal_input()
            try:
                code = launch(None if selected == "new" else selected)
            except LaunchRefused as error:
                message = error.format_message()
            else:
                if code is not None:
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
    show_start: bool,
    interactive_page: bool,
) -> int | None:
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
            return _overseer.continue_session(home, selected, after_start=mark_started, pause_for_warnings=interactive_page, channels=channels, no_channel=no_channel, arguments=arguments)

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
            first=not show_start,
            after_start=mark_started,
            pause_for_warnings=interactive_page,
        )
    except (AccountError, ChannelError, LauncherError, RepositoryError, SettingsError, _overseer.OverseerError, OSError, ValueError) as error:
        refusal = LaunchRefused if interactive_page and not started else ClickException
        raise refusal(error_line(str(error)).removeprefix("Error: ")) from None


def show_start_page(repo: Path, home: Path, command: str, *, no_color: bool, launch: Callable[[str | None], int | None]) -> int:
    views = {
        "Guardians": lambda _stopped: _guardians_view(home, command),
        "Limits": lambda stopped: _limits_view(home, command, stop_requested=stopped),
        "Status": lambda _stopped: _status_view(repo, home, command),
    }
    return start_page(home, no_color=no_color, launch=launch, views=views)


def _guardians_view(home: Path, command: str) -> View:
    from legion.cli._guardian_view import guardian_view
    from legion.core._guardian_row import guardian_rows

    try:
        return guardian_view(guardian_rows(home), legion=command)
    except ValueError as error:
        return View([Lines([Cell(str(error), role="danger")])])


def _limits_view(home: Path, command: str, *, stop_requested: Callable[[], bool]) -> View:
    from legion.cli._limits_view import limits_view
    from legion.core._plugin import PackagedToolsError
    from legion.services import limits
    from legion.services.dispatch._remote_run import probe_worker_account
    from legion.services.limits.limit_probes import LimitsError

    try:
        accounts = limits.configured_accounts(home)
        if not accounts:
            return View([Lines([NO_ACCOUNTS.replace("legion account add", f"{command} account add")])])
        return limits_view(limits.limits(home, [agent.id for agent in accounts], remote_probe=partial(probe_worker_account, stop_requested=stop_requested), stop_requested=stop_requested))
    except (LimitsError, PackagedToolsError) as error:
        return View([Lines([Cell(str(error), role="danger")])])


def _status_view(repo: Path, home: Path, command: str) -> View:
    from legion.cli._status_view import status_view
    from legion.services.repository._repository import RepositoryError
    from legion.services.status import status as status_report
    from legion.services.strategy import StrategyError

    try:
        report = status_report(repo, home)
        view = status_view(report, home=home, legion=command)
        return View([*view.pieces, Lines([Cell(warning, role="danger") for warning in report.warnings])], note=view.note)
    except (RepositoryError, StrategyError, OSError) as error:
        return View([Lines([Cell(str(error), role="danger")])])
