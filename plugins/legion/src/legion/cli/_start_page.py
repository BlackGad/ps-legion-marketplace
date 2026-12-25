from __future__ import annotations

import sys
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from functools import partial
from pathlib import Path
from threading import Thread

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
from legion.cli.reports._report import Report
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
from legion.core import _settings_io
from legion.core._output import error_line
from legion.core._settings_models import Agent
from legion.services.guardians._overseer_error import OverseerError
from legion.services.launch._request import LaunchRequest
from legion.services.stores import Stores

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
    count = len(report.read().data.issues)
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


def _inbox_count(home: Path) -> Cell:
    from legion.cli._inbox_view import count_text
    from legion.host._post_client import PostClient, post_http
    from legion.services.post._inbox_models import InboxListing, InboxRequest

    with post_http(1) as http:
        count = PostClient(http, home).inbox(InboxRequest(action="count"), InboxListing).total
    return Cell(count_text(count) if count else "", role="owner")


def _channels_preview(home: Path) -> Cell:
    from legion.cli._channel_view import preview_cell
    from legion.host._channel_client import ChannelClient
    from legion.host._post_client import PostClient, post_http

    with post_http(1) as http:
        return preview_cell(ChannelClient(PostClient(http, home)).channels())


def _other_channels(stores: Stores, command: str) -> str:
    # How to manage the channels that the Channels page does not show.
    from legion.services.status._settings import settings_status

    settings = settings_status(stores.home).parsed_settings
    if settings is None or not settings.channels:
        return ""
    kinds = " and ".join(sorted({channel.kind.title() for channel in settings.channels}))
    return f"{kinds} channels: {command} channel list, add, remove"


def open_channels(stores: Stores, command: str, color: bool) -> None:
    from legion.cli._channel_page import ChannelPage
    from legion.cli._channels_page import ChannelsPage
    from legion.cli._connect_page import ConnectPage
    from legion.cli._key_page import KeyPage
    from legion.cli._menu_item_page import MenuItemPage
    from legion.cli._repository_prompt import RepositoryPrompt
    from legion.cli._topic_page import TopicPage
    from legion.host._channel_client import ChannelClient
    from legion.host._post_client import PostClient, post_http

    with post_http(10) as http:
        client = ChannelClient(PostClient(http, stores.home))
        key = KeyPage(client, color=color)
        topic = TopicPage(client, stores.guardians, RepositoryPrompt(stores.home, color=color), color=color)
        ChannelsPage(
            client,
            stores.guardians,
            ChannelPage(client, stores.guardians, topic, MenuItemPage(client, color=color), key, color=color),
            topic,
            ConnectPage(client, key, topic, color=color),
            partial(_other_channels, stores, command),
            color=color,
        ).show()


def _open_inbox(stores: Stores, color: bool) -> None:
    from legion.cli._inbox_files import InboxFiles
    from legion.cli._inbox_page import InboxPage
    from legion.cli._status_commands import run_page_command
    from legion.host._post_client import PostClient, post_http

    with post_http(30) as http:
        client = PostClient(http, stores.home)
        InboxPage(
            client,
            stores.guardians,
            InboxFiles(client, stores.home / ".legion/temp/inbox-files", click.launch, color=color),
            partial(run_page_command, stores.home, ["service", "register"], "Inbox"),
            color=color,
        ).show()


def _open_options(home: Path, color: bool) -> None:
    from legion.cli._finished_letters_option import FinishedLettersOption
    from legion.cli._options_page import OptionsPage
    from legion.host._post_client import PostClient, post_http

    with post_http(30) as http:
        OptionsPage([FinishedLettersOption(home, PostClient(http, home), color=color)], color=color).show()


def start_page(stores: Stores, command: str, *, no_color: bool, launch: Callable[[str | None, Agent | None], int | None]) -> int:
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
    status = StatusReport(stores, command)

    def open_status() -> None:
        from legion.cli._status_commands import run_page_command
        from legion.cli._status_page import StatusPage

        StatusPage(status, partial(run_page_command, stores.home, page="Status"), color=color).show()

    def guardian_names() -> Cell:
        return Cell(", ".join(row.name for row in guardians.read().data if row.name), role="guardian")

    readers = {
        "Guardians": guardian_names,
        "Channels": partial(_channels_preview, stores.home),
        "Status": partial(_status_problems, status),
        "Inbox": partial(_inbox_count, stores.home),
    }
    refresh_previews = partial(_refresh_previews, readers, previews, pending_previews)

    reports = ActionGroup(
        [
            Action("Guardians", Cell("Guardians", role="hint"), partial(actions.run, "Guardians", guardians_page.show), enter="Open"),
            Action("Channels", Cell("Channels", role="hint"), partial(actions.run, "Channels", partial(open_channels, stores, command, color)), enter="Open"),
            report_action("Limits", LimitsReport(stores.home, command=command)),
            Action("Status", Cell("Status", role="hint"), partial(actions.run, "Status", open_status), enter="Open"),
            Action("Inbox", Cell("Inbox", role="hint"), partial(actions.run, "Inbox", partial(_open_inbox, stores, color)), enter="Open"),
            Action("Options", Cell("Options", role="hint"), partial(actions.run, "Options", partial(_open_options, stores.home, color)), enter="Open"),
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
        request = replace(
            request,
            session_id=selected,
            account=selected_account.id if selected_account is not None else request.account,
            tool=selected_account.tool if selected_account is not None else request.tool,
        )

    started = False

    def mark_started() -> None:
        nonlocal started
        started = True

    try:
        if (session_id := request.session_id) is not None:
            from legion.services.launch import _start
            from legion.services.launch._session import prepare_continuation

            request.check_channels()
            plan = prepare_continuation(request, session_id, stores)
            return _start.start_launch(plan, after_start=mark_started, stores=stores)
        from legion.cli._new_session import new_session

        return new_session(request, stores, owner_command=owner_command, no_color=no_color, first=not interactive_page, after_start=mark_started)
    except (AccountError, ChannelError, LauncherError, RepositoryError, _settings_io.SettingsError, OverseerError, OSError, ValueError) as error:
        message = error_line(str(error)).removeprefix("Error: ")
        if interactive_page and not started:
            accounts = error.accounts if request.session_id is not None and isinstance(error, OverseerError) else None
            raise LaunchRefused(message, accounts=accounts) from None
        if request.session_id is not None and isinstance(error, OverseerError) and error.accounts is not None:
            message += " Run `legion`, pick the session and choose an account."
        raise click.ClickException(message) from None
