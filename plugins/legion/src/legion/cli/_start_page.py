import sys
from collections.abc import Callable
from concurrent.futures import Future
from functools import partial
from pathlib import Path
from threading import Thread

from click import ClickException

from legion.cli._guardian_page import GuardianPage
from legion.cli._guardians_page import GuardiansPage
from legion.cli._launch_refused import LaunchRefused
from legion.cli._new_session_page import NewSessionPage
from legion.cli._output_options import color_enabled
from legion.cli._page_actions import PageActions
from legion.cli._report_output import ReportOutput
from legion.cli._session_actions import SessionActions
from legion.cli._session_view import session_list_view
from legion.cli.reports._guardians import GuardiansReport
from legion.cli.reports._limits import LimitsReport
from legion.cli.reports._report import Report, ReportError
from legion.cli.reports._sessions import SessionsReport
from legion.cli.reports._status import StatusReport
from legion.console import (
    Action,
    Cell,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._output import error_line
from legion.core._settings_io import SettingsError
from legion.core._settings_models import Agent
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._session_row import recent_sessions
from legion.services.sessions._session_store import SessionStore

RECENT = 5


def _report_view(name: str, report: Report) -> View:
    view = ReportOutput.page_view(report)
    pieces = list(view.pieces)
    for index, piece in enumerate(pieces):
        if isinstance(piece, Section):
            if piece == Section(name):
                del pieces[index]
            break
    return View(pieces, note=view.note)


def _status_problems(report: StatusReport) -> Cell:
    try:
        count = len(report.read(check_uv=False).data.problems)
    except ReportError:
        count = 1
    return Cell(f"{count} {'problem' if count == 1 else 'problems'}" if count else "", role="low")


def _refresh_previews(readers: dict[str, Callable[[], Cell]], previews: dict[str, Cell], pending: dict[str, Future[None]], invalidate: Callable[[], None]) -> None:
    def read(name: str, load: Callable[[], Cell], done: Future[None]) -> None:
        try:
            previews[name] = load()
        except Exception:
            # A preview is optional. Keep the last value if refreshing it fails.
            pass
        finally:
            done.set_result(None)

    for name, load in readers.items():
        existing = pending.get(name)
        if existing is None or existing.done():
            existing = pending[name] = Future()
            Thread(target=read, args=(name, load, existing), daemon=True).start()
        existing.add_done_callback(lambda _done: invalidate())


def start_page(repo: Path, home: Path, command: str, *, no_color: bool, launch: Callable[[str | None], int | None], guardian_store: GuardianStore, session_store: SessionStore) -> int:
    color = color_enabled(sys.stdout, no_color=no_color)
    pending: dict[str, Future[View]] = {}
    previews: dict[str, Cell] = {}
    pending_previews: dict[str, Future[None]] = {}
    actions = PageActions()
    show_all = False
    code = None
    session_actions = SessionActions(home, color=color, guardian_store=guardian_store, session_store=session_store)

    def run_session(identity: str | None, copy_to: Agent | None = None) -> None:
        nonlocal code
        actions.selected = identity or "new"
        code = session_actions.launch(identity, launch, copy_to=copy_to)

    def open_all() -> None:
        nonlocal show_all
        show_all = True
        actions.selected = ""

    def open_report(name: str, report: Report) -> None:
        actions.selected = name
        existing = pending.get(name)

        page = Page(View([Section(name)]), color=color)
        pending[name] = page.show(partial(_report_view, name, report), pending=existing if existing is not None and not existing.done() else None)

    def report_action(name: str, report: Report) -> Action[str | None]:
        return Action(name, Cell(name, role="hint"), partial(open_report, name, report), enter="Open")

    guardians = GuardiansReport(home, command, guardian_store=guardian_store, session_store=session_store)
    guardians_page = GuardiansPage(
        home,
        guardians,
        GuardianPage(home, color=color, guardian_store=guardian_store, session_store=session_store),
        NewSessionPage(home, color=color, guardian_store=guardian_store),
        color=color,
        guardian_store=guardian_store,
    )
    status = StatusReport(repo, home, command, guardian_store=guardian_store, session_store=session_store)

    def guardian_names() -> Cell:
        return Cell(", ".join(row.name for row in guardians.read().data if row.name), role="guardian")

    refresh_previews = partial(_refresh_previews, {"Guardians": guardian_names, "Status": partial(_status_problems, status)}, previews, pending_previews)

    reports = ActionGroup(
        [
            Action("Guardians", Cell("Guardians", role="hint"), partial(actions.run, "Guardians", guardians_page.show), enter="Open"),
            report_action("Limits", LimitsReport(home, command=command)),
            report_action("Status", status),
        ],
        "Legion views",
    )
    sessions = SessionsReport(home, command, guardian_store=guardian_store, session_store=session_store)
    while code is None:
        reading = sessions.read()
        available = reading.data if show_all else recent_sessions(reading.data)
        shown = available if show_all else available[:RECENT]
        if actions.selected in {row.id for row in reading.data} - {row.id for row in shown}:
            show_all = True
            continue
        view = session_list_view(show_all=show_all, message=actions.message, warnings=reading.warnings, command=command)
        groups = [session_actions.group(shown, lambda identity: actions.run(identity, partial(run_session, identity)), apply=actions.run, show_empty=not reading.warnings)]
        if not show_all:
            groups.insert(0, ActionGroup([Action("new", Cell("New session", mark="add", role="add"), partial(actions.run, "new", partial(run_session, None)), enter="Open")]))
        groups.extend(session_actions.navigation(available, show_all=open_all if len(reading.data) > len(shown) else None, launch=run_session, apply=actions.run))
        if not show_all:
            groups.append(reports)
        action = Page(view, groups, color=color).choose(first=not show_all, selected=actions.selected, previews=None if show_all else previews, refresh=None if show_all else refresh_previews)
        actions.message = ""
        if action is not None:
            action()
        elif show_all:
            show_all = False
            actions.selected = "all"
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
    guardian_store: GuardianStore,
    session_store: SessionStore,
) -> int | None:
    from legion.cli._new_session_page import launch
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
                home, selected, after_start=mark_started, channels=channels, no_channel=no_channel, arguments=arguments, guardian_store=guardian_store, session_store=session_store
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
            guardian_store=guardian_store,
            session_store=session_store,
        )
    except (AccountError, ChannelError, LauncherError, RepositoryError, SettingsError, _overseer.OverseerError, OSError, ValueError) as error:
        message = error_line(str(error)).removeprefix("Error: ")
        if interactive_page and not started:
            accounts = error.accounts if selected is not None and isinstance(error, _overseer.OverseerError) else None
            raise LaunchRefused(message, accounts=accounts) from None
        if selected is not None and isinstance(error, _overseer.OverseerError) and error.accounts is not None:
            message += " Run `legion`, pick the session and choose an account. It continues from a copy of the handoff."
        raise ClickException(message) from None
