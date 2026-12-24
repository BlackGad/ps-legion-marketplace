from __future__ import annotations

import sys
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from functools import partial
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING

import click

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
from legion.console._page import Page, discard_terminal_input
from legion.core import _settings_io, _stop_event
from legion.core._output import NO_ACCOUNTS, error_line
from legion.core._settings_models import Agent
from legion.services.guardians._guardian_choice import GuardianChoice
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch._request import LaunchRequest, launch_folder
from legion.services.stores import Stores

if TYPE_CHECKING:
    from legion.services.launch._plan import LaunchPlan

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


def start_page(repo: Path, stores: Stores, command: str, *, no_color: bool, launch: Callable[[str | None, Agent | None], int | None]) -> int:
    color = color_enabled(sys.stdout, no_color=no_color)
    pending: dict[str, Future[View]] = {}
    previews: dict[str, Cell] = {}
    pending_previews: dict[str, Future[None]] = {}
    actions = PageActions()
    show_all = False
    code = None
    session_actions = SessionActions(stores, color=color)

    def run_session(identity: str | None, selected_account: Agent | None = None) -> None:
        nonlocal code
        actions.selected = identity or "new"
        code = session_actions.launch(identity, launch, selected_account)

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

    guardians = GuardiansReport(stores, command)
    guardians_page = GuardiansPage(
        stores.guardians,
        guardians,
        GuardianPage(stores, color=color),
        NewSessionPage(stores.guardians, color=color),
        color=color,
    )
    status = StatusReport(repo, stores, command)

    def guardian_names() -> Cell:
        return Cell(", ".join(row.name for row in guardians.read().data if row.name), role="guardian")

    refresh_previews = partial(_refresh_previews, {"Guardians": guardian_names, "Status": partial(_status_problems, status)}, previews, pending_previews)

    reports = ActionGroup(
        [
            Action("Guardians", Cell("Guardians", role="hint"), partial(actions.run, "Guardians", guardians_page.show), enter="Open"),
            report_action("Limits", LimitsReport(stores.home, command=command)),
            report_action("Status", status),
        ],
        "Legion views",
    )
    sessions = SessionsReport(stores, command)
    while code is None:
        reading = sessions.read()
        shown = reading.data if show_all else reading.data[:RECENT]
        if actions.selected in {row.id for row in reading.data} - {row.id for row in shown}:
            show_all = True
            continue
        view = session_list_view(show_all=show_all, message=actions.message, warnings=reading.warnings, command=command)
        groups = [session_actions.group(shown, lambda identity: actions.run(identity, partial(run_session, identity)), apply=actions.run, switch_account=run_session, show_empty=not reading.warnings)]
        if not show_all:
            groups.insert(0, ActionGroup([Action("new", Cell("New session", mark="add", role="add"), partial(actions.run, "new", partial(run_session, None)), enter="Open")]))
        if len(reading.data) > len(shown):
            groups.append(ActionGroup([Action("all", Cell("Show all", role="side"), open_all, enter="Open")]))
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
    selected_account: Agent | None = None,
    *,
    request: LaunchRequest,
    stores: Stores,
    owner_command: str,
    no_color: bool,
    interactive_page: bool,
) -> int | None:
    from legion.services.accounts._accounts import AccountError
    from legion.services.accounts._launchers import LauncherError
    from legion.services.channels._channel import ChannelError
    from legion.services.repository._repository import RepositoryError

    if selected is not None:
        request = replace(request, session_id=selected, account=selected_account or request.account)

    started = False

    def mark_started() -> None:
        nonlocal started
        started = True

    try:
        if request.session_id is not None:
            from legion.services.launch import _start
            from legion.services.launch._session import prepare_continuation

            request.check_channels()
            plan = prepare_continuation(request, stores)
            return _start.start_launch(plan, after_start=mark_started, stores=stores)
        return _new_session(request, stores, owner_command=owner_command, no_color=no_color, first=not interactive_page, after_start=mark_started)
    except (AccountError, ChannelError, LauncherError, RepositoryError, _settings_io.SettingsError, OverseerError, OSError, ValueError) as error:
        message = error_line(str(error)).removeprefix("Error: ")
        if interactive_page and not started:
            accounts = error.accounts if request.session_id is not None and isinstance(error, OverseerError) else None
            raise LaunchRefused(message, accounts=accounts) from None
        if request.session_id is not None and isinstance(error, OverseerError) and error.accounts is not None:
            message += " Run `legion`, pick the session and choose an account."
        raise click.ClickException(message) from None


def _new_session(
    request: LaunchRequest,
    stores: Stores,
    *,
    owner_command: str,
    no_color: bool,
    first: bool = True,
    after_start: Callable[[], None] | None = None,
) -> int | None:
    home = stores.home
    interactive_input = sys.stdin.isatty()
    terminal = interactive_input and sys.stdout.isatty()
    explicit = request.guardian
    account = request.account.id if isinstance(request.account, Agent) else request.account
    fully_specified = bool(explicit and explicit.id and account)
    pages = NewSessionPage(stores.guardians, color=color_enabled(sys.stdout, no_color=no_color))
    missing_options = f"Without a terminal, run {owner_command} --guardian <id> --account <id> or {owner_command} --session <short id>"
    request.check_channels()
    explicit_pair = request.pairing
    if not terminal and explicit_pair is None and not fully_specified:
        raise OverseerError(missing_options)
    settings = _settings_io.load_or_empty(home)
    if not settings.agents and explicit_pair is None:
        message = NO_ACCOUNTS.replace("legion account add", f"{owner_command} account add")
        if not fully_specified:
            pages.no_accounts(message, first=first)
            if not first:
                click.echo(message, err=True)
                return None
        raise OverseerError(message)
    request = replace(request, folder=launch_folder(request.folder))
    if explicit_pair is not None:
        from legion.cli._launch_prompt import check_pairing_request

        check_pairing_request(settings, home, explicit_pair, account=account, tool=request.tool, terminal=interactive_input, owner_command=owner_command)

    from legion.services.launch._plan import prepare_launch

    def prepare(choice: GuardianChoice, first: bool) -> LaunchPlan | None:
        pairing = explicit_pair
        console_only = request.no_channel
        if choice.selection == "first" and pairing is None and not (request.channels or console_only):
            from legion.cli._launch_prompt import ask_pairing
            from legion.services.channels import _pairing

            kinds = _pairing.pairing_options(settings, choice.id, account, request.tool)
            if kinds:
                pairing = ask_pairing(settings, stores.guardians, choice.id, kinds)
                console_only = pairing is None and not any(row.guardian == choice.id for row in settings.channels)
        chosen = replace(request, guardian=choice, no_channel=console_only, pairing=pairing)
        try:
            return prepare_launch(chosen, stores, settings)
        except OverseerError as error:
            if not terminal or not error.accounts:
                raise
            name = choice.identity.name if choice.identity is not None else stores.guardians.guardian_name(choice.id)
            selected = pages.account(name, error.accounts, error.last, first=first)
        return prepare_launch(replace(chosen, account=account or selected), stores, settings) if selected is not None else None

    if explicit is None and not terminal:
        raise OverseerError(missing_options)
    ready = pages.guardian(explicit, prepare, first=first) if explicit is None or (terminal and not fully_specified) else prepare(explicit, first)
    if ready is None:
        return None
    if terminal and not fully_specified:
        discard_terminal_input()
    return _start_prepared(ready, stores, explicit_pair=explicit_pair is not None, after_start=after_start)


def _start_prepared(ready: LaunchPlan, stores: Stores, *, explicit_pair: bool, after_start: Callable[[], None] | None) -> int:
    from legion.services.launch import _start

    if not explicit_pair:
        from legion.services.lifecycle._lifecycle import first_run

        first_run(stores.home)
    pairing_command = "this again"
    if ready.pairing is not None and not explicit_pair:
        pairing_command = f"legion --pair {ready.pairing.channel} --kind {ready.pairing.kind}"
    code = _start.start_launch(ready, pairing_command=pairing_command, after_start=after_start, stores=stores)
    if ready.pairing is not None and code and not _stop_event.stop_raised(stores.home):
        click.echo(error_line(f"the launch failed with exit code {code}"), err=True)
    return code
