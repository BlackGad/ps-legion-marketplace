from collections.abc import Callable
from functools import partial

import click

from legion.cli._status_view import issue_action, status_groups, status_title
from legion.cli.reports._status import StatusReport
from legion.console import (
    Action,
    Cell,
    Lines,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.services.status._models import Issue, IssueCode


class StatusPage:
    def __init__(self, report: StatusReport, run: Callable[[list[str]], None], *, color: bool) -> None:
        self.report = report
        self.run = run
        self.color = color

    def show(self) -> None:
        selected = ""
        while True:
            report = self.report.read().data
            groups = []
            for group in status_groups(report):
                rows = []
                for index, row in enumerate(group.rows):
                    label, *cells = row.cells
                    issue = row.issue
                    if issue and issue.code == IssueCode.CHECK_FAILED and group.columns:
                        cells[-1] = Cell(issue.message, role="danger")
                    identity = f"{group.title}:{issue.item}:{issue.code}:{issue.message}" if issue else f"{group.title}:{index}"
                    enter = issue_action(issue) if issue else ""
                    rows.append(Action(identity, label, partial(self._apply, identity, issue) if issue else None, [*cells, Cell(enter, role="hint")], enter=enter))
                columns = [*group.columns, ""] if group.columns else []
                groups.append(ActionGroup(rows, group.title, columns=columns, empty=group.empty, compact_columns=[0, len(columns) - 2, len(columns) - 1] if columns else []))
            if report.show_setup and not report.accounts:
                guide = Cell(f"Run {self.report.command} account add to see the tools.", role="side")
                groups.append(ActionGroup([Action("first-account-help", guide, None)], "Next: add your first account"))
            action = Page(View([Section(status_title(report))]), groups, color=self.color).choose(first=False, selected=selected)
            if action is None:
                return
            selected = action() or ""

    def _apply(self, identity: str, issue: Issue) -> str:
        if issue.fix is None:
            return identity
        if issue.fix.command is None:
            Page(View([Section(issue.item), Lines([issue.message])]), color=self.color).choose(first=False)
            return identity
        click.echo(issue.message)
        if issue.code == IssueCode.ACCOUNT_SIGNED_OUT and not click.confirm(f"Open interactive sign-in for {issue.item}?"):
            return identity
        if issue.code == IssueCode.SERVICE_STOPPED and not click.confirm("Register the Legion service to start now and at login?"):
            return identity
        self.run(issue.fix.command.split()[1:])
        return identity
