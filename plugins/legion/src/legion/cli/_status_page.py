from collections.abc import Callable
from concurrent.futures import Future
from functools import partial

import click

from legion.cli._status_commands import service_register_question
from legion.reports._status_view import issue_action, status_groups, status_title
from legion.reports._status import StatusReport
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.services.status._models import Issue, IssueCode, StatusReport as StatusData


class StatusPage:
    def __init__(self, report: StatusReport, run: Callable[[list[str]], None], *, color: bool) -> None:
        self.report = report
        self.run = run
        self.color = color

    def show(self) -> None:
        selected = ""
        page: Page[str] = Page(View([Section("Status"), Lines(["Loading…"])]), color=self.color)
        while True:
            action = page.choose(first=False, selected=selected, reload=self._reader())
            if action is None:
                return
            selected = action() or ""

    def _reader(self) -> Callable[[], Page[str] | None]:
        previous: StatusData | None = None

        def reload() -> Page[str] | None:
            nonlocal previous
            report = self.report.read().data
            if report == previous:
                return None
            updated = self._page(report)
            previous = report
            return updated

        return reload

    def _page(self, report: StatusData) -> Page[str]:
        groups = []
        for group in status_groups(report):
            rows = []
            for row in group.rows:
                label, *cells = row.cells
                issue = row.issue
                identity = f"{group.title}:{row.id}"
                enter = issue_action(issue) if issue else ""
                # Keep action text clear of the terminal's last column when space is tight.
                hint = Cell(f"{enter} " if enter else "", role="hint")
                rows.append(Action(identity, label, partial(self._apply, identity, issue, report.legion.version) if issue else None, [*cells, hint], enter=enter))
            columns = [*group.columns, ""] if group.columns else []
            groups.append(ActionGroup(rows, group.title, columns=columns, empty=group.empty, compact_columns=[0, len(columns) - 2, len(columns) - 1] if columns else []))
        if report.show_setup and not report.accounts:
            guide = Cell(f"Run {self.report.command} account add to see the tools.", role="side")
            groups.append(ActionGroup([Action("first-account-help", guide, None)], "Next: add your first account"))
        return Page(View([Section(status_title(report))]), groups, color=self.color)

    def _apply(self, identity: str, issue: Issue, version: str | None) -> str:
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
        try:
            if question and not click.confirm(question):
                return identity
        except click.Abort:
            return identity
        self.run(issue.fix.command.removeprefix(self.report.command + " ").split())
        return identity
