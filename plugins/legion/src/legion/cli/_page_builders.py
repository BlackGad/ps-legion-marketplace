# Builds the pages of `legion` with their connections.
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path

import click

from legion.cli._authorization_page import AuthorizationPage
from legion.cli._guardian_page import GuardianPage
from legion.cli._guardians_page import GuardiansPage
from legion.cli._new_session_page import NewSessionPage
from legion.cli._output_options import color_enabled
from legion.cli._report_page import ReportPage
from legion.cli._session_actions import SessionActions
from legion.cli._start_page import StartEntry, StartPage
from legion.reports._guardians import GuardiansReport
from legion.reports._limits import LimitsReport
from legion.reports._sessions import SessionsReport
from legion.reports._status import StatusReport
from legion.console import Cell
from legion.core._settings_models import Agent
from legion.services.dashboard._tokens import TokenStore
from legion.services.stores import Stores


def start_page(stores: Stores, command: str, *, no_color: bool, launch: Callable[[str | None, Agent | None], int | None]) -> StartPage:
    color = color_enabled(sys.stdout, no_color=no_color)
    guardians = GuardiansReport(stores, command)
    status = StatusReport(stores, command)
    authorization = AuthorizationPage(TokenStore(stores.home), color=color)
    entries = [
        StartEntry("Guardians", partial(_open_guardians, stores, guardians, color), partial(_guardian_names, guardians)),
        StartEntry("Channels", partial(open_channels, stores, color), partial(_channels_preview, stores.home)),
        StartEntry("Limits", ReportPage("Limits", LimitsReport(stores.home, command=command), color=color).show),
        StartEntry("Status", partial(_open_status, stores.home, status, color)),
        StartEntry("Dashboard", partial(_open_dashboard, stores, color)),
        StartEntry("Inbox", partial(_open_inbox, stores, color), partial(_inbox_count, stores.home)),
        StartEntry("Authorization", authorization.show, authorization.count),
        StartEntry("Options", partial(_open_options, stores.home, color)),
    ]
    return StartPage(SessionsReport(stores, command), SessionActions(stores, command, color=color), entries, launch, partial(_run_install, stores.home, color), status, command=command, color=color)


def open_channels(stores: Stores, color: bool, *, channel_id: str | None = None) -> None:
    from legion.cli._channel_page import ChannelPage
    from legion.cli._channels_page import ChannelsPage
    from legion.cli._connect_page import ConnectPage
    from legion.cli._key_page import KeyPage
    from legion.cli._menu_item_page import MenuItemPage
    from legion.cli._page_helpers import show_problem
    from legion.cli._repository_prompt import RepositoryPrompt
    from legion.cli._topic_page import TopicPage
    from legion.host._channel_client import ChannelClient
    from legion.host._post_client import PostClient, post_http
    from legion.services.post.letters import PostError

    with post_http(10) as http:
        client = ChannelClient(PostClient(http, stores.home))
        key = KeyPage(client, color=color)
        topic = TopicPage(client, stores.guardians, RepositoryPrompt(stores.home, color=color), color=color)
        channel = ChannelPage(client, stores.guardians, topic, MenuItemPage(client, color=color), key, color=color)
        if channel_id is not None:
            try:
                message = channel.show(channel_id)
            except PostError as error:
                message = str(error)
            if message:
                show_problem("Channels", message, color=color)
            return
        ChannelsPage(
            client,
            stores.guardians,
            channel,
            topic,
            ConnectPage(client, key, topic, color=color),
            color=color,
        ).show()


def _open_guardians(stores: Stores, report: GuardiansReport, color: bool) -> None:
    GuardiansPage(stores.guardians, report, GuardianPage(stores, color=color), NewSessionPage(stores.guardians, color=color), color=color).show()


def _open_status(home: Path, report: StatusReport, color: bool) -> None:
    from legion.cli._status_commands import run_page_command
    from legion.cli._status_page import StatusPage

    def run(args: list[str]) -> None:
        if args == ["install"]:
            _run_install(home, color)
        run_page_command(home, args, "Status")

    StatusPage(report, run, color=color).show()


def _run_install(home: Path, color: bool) -> None:
    from legion.cli import main

    # On Windows, command replacement waits for this process to exit.
    raise click.exceptions.Exit(main.main(["--home", str(home), *([] if color else ["--no-color"]), "install"], standalone_mode=False) or 0)


def _open_dashboard(stores: Stores, color: bool) -> None:
    from legion.cli._dashboard_command import dashboard_letters
    from legion.cli._dashboard_page import DashboardPage
    from legion.reports._dashboard import DashboardReport

    DashboardPage(DashboardReport(stores, partial(dashboard_letters, stores.home)), color=color).show()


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
    from legion.core._validate import load_descriptors
    from legion.host._post_client import PostClient, post_http

    with post_http(30) as http:
        letters = FinishedLettersOption(home, PostClient(http, home), color=color)
        OptionsPage(home, load_descriptors(), letters, color=color).show()


def _guardian_names(report: GuardiansReport) -> Cell:
    return Cell(", ".join(row.name for row in report.read().data if row.name), role="guardian")


def _inbox_count(home: Path) -> Cell:
    from legion.reports._inbox_view import count_text
    from legion.host._post_client import PostClient, post_http
    from legion.services.post.letters import InboxListing, InboxRequest

    with post_http(1) as http:
        count = PostClient(http, home).inbox(InboxRequest(action="count"), InboxListing).total
    return Cell(count_text(count) if count else "", role="owner")


def _channels_preview(home: Path) -> Cell:
    from legion.reports._channel_view import preview_cell
    from legion.host._channel_client import ChannelClient
    from legion.host._post_client import PostClient, post_http

    with post_http(1) as http:
        return preview_cell(ChannelClient(PostClient(http, home)).channels())
