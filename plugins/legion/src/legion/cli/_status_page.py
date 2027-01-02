from collections.abc import Callable
from concurrent.futures import Future
from contextlib import suppress
from functools import partial

import click

from legion.cli._add_account_page import AddAccountPage
from legion.cli._new_session_page import NewSessionPage
from legion.cli._page_actions import repair_row
from legion.cli._page_builders import open_channels
from legion.cli._status_commands import service_register_question
from legion.reports._status_view import issue_action, status_groups, status_title
from legion.reports._status import StatusReport, install_issues
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._settings_io import repair_home
from legion.services.status._models import Issue, IssueCode


class StatusPage:
    def __init__(self, report: StatusReport, run: Callable[[list[str]], None], *, color: bool) -> None:
        self.report = report
        self.run = run
        self.color = color

    def show(self) -> None:
        selected = ""
        page: Page[str] = Page(View([Section("Status")]), color=self.color)
        while action := page.choose(first=False, selected=selected, reload=self._reader):
            selected = action() or ""
            if selected == "repair":
                self.run(["install"])
                return

    def _reader(self) -> Page[str]:
        report = self.report.read().data
        repairs = install_issues(report.issues, self.report.command)
        groups = []
        for group in status_groups(report):
            rows = [repair_row(repairs, lambda: "repair", details=True)] if group.title == "Legion" and repairs else []
            for row in group.rows:
                label, *cells = row.cells
                issue = row.issue
                if issue in repairs:
                    continue
                identity = f"{group.title}:{row.id}"
                enter = issue_action(issue) if issue else ""
                # Keep action text clear of the terminal's last column when space is tight.
                hint = Cell(f"{enter} " if enter else "", role="hint")
                rows.append(Action(identity, label, partial(self._apply, identity, issue, report.legion.version) if issue else None, [*cells, hint], enter=enter))
            columns = [*group.columns, ""] if group.columns else []
            groups.append(ActionGroup(rows, group.title, columns=columns, empty=group.empty, compact_columns=[0, len(columns) - 2, len(columns) - 1] if columns else []))
            if group.title == "Accounts":
                groups.append(ActionGroup([Action("add-account", Cell("Add an account", mark="add", role="add"), self._add_account, enter="Open", default_focus=False)]))
        return Page(View([Section(status_title(report))]), groups, color=self.color)

    def _add_account(self) -> str:
        with suppress(KeyboardInterrupt):
            AddAccountPage(self.report.stores.home, self.report.command, self.run, color=self.color).show()
        return "add-account"

    def _apply(self, identity: str, issue: Issue, version: str | None) -> str:
        if issue.code == IssueCode.GUARDIAN_NEEDS_DUTY:
            NewSessionPage(self.report.stores.guardians, color=self.color).repair_guardian(issue.item)
            return identity
        if issue.code == IssueCode.CHANNEL_CONNECTION:
            open_channels(self.report.stores, self.color, channel_id=issue.item)
            return identity
        if issue.code == IssueCode.SETTINGS_RETIRED:
            for message in repair_home(self.report.stores.home):
                click.echo(message)
            return identity
        if issue.fix is None or issue.fix.command is None:
            details: Future[View] = Future()
            details.set_result(View([Lines([Cell(issue.message, role="danger")])]))
            Page(View([Section(issue.item)]), color=self.color).show(details.result, pending=details)
            return identity
        click.echo(issue.message)
        question = None
        if issue.code == IssueCode.ACCOUNT_SIGNED_OUT:
            question = f"Open interactive sign-in for {issue.item}?"
        elif issue.code == IssueCode.SERVICE_STOPPED:
            question = service_register_question(version)
        elif issue.code == IssueCode.SERVICE_OUTDATED:
            question = "Restart the Legion service now and start it at login?"
        try:
            if question and not click.confirm(question):
                return identity
        except click.Abort:
            return identity
        self.run(issue.fix.command.removeprefix(self.report.command + " ").split())
        return identity
