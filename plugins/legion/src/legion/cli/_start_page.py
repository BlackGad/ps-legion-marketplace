from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import partial
from threading import Lock

from legion.cli._page_actions import PageActions, repair_row
from legion.cli._previews import Previews
from legion.cli._session_actions import SessionActions
from legion.reports._session_view import session_list_view
from legion.reports._sessions import SessionsReport
from legion.reports._status import StatusReport, install_issues
from legion.console import Action, Cell, View
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._settings_models import Agent
from legion.services.sessions._session_row import SessionRow

RECENT = 5


@dataclass(frozen=True)
class StartEntry:
    name: str
    open: Callable[[], None]
    preview: Callable[[], Cell] | None = None


class StartPage:
    def __init__(
        self,
        sessions: SessionsReport,
        session_actions: SessionActions,
        entries: Sequence[StartEntry],
        launch: Callable[[str | None, Agent | None], int | None],
        install: Callable[[], None],
        status: StatusReport,
        *,
        command: str,
        color: bool,
    ) -> None:
        self.sessions = sessions
        self.session_actions = session_actions
        self.entries = entries
        self.launch = launch
        self.install = install
        self.status = status
        self.status_read = Lock()
        self.command = command
        self.color = color
        self.previews = Previews({entry.name: entry.preview for entry in entries if entry.preview is not None})
        self.actions = PageActions()
        self.show_all = False
        self.code: int | None = None

    def show(self, *, notice: Cell | None = None) -> int:
        while self.code is None:
            reading = self.sessions.read()
            shown = reading.data if self.show_all else reading.data[:RECENT]
            if self.actions.selected in {row.id for row in reading.data} - {row.id for row in shown}:
                self.show_all = True
                continue
            view = session_list_view(show_all=self.show_all, message=self.actions.message, warnings=reading.warnings, command=self.command, notice=notice)
            groups = self._groups(shown, more=len(reading.data) > len(shown), show_empty=not reading.warnings)
            action = Page(view, groups, color=self.color).choose(
                first=not self.show_all,
                selected=self.actions.selected,
                previews=None if self.show_all else self.previews.values,
                load_previews=None if self.show_all else self.previews.refresh,
                reload=None if self.show_all else partial(self._with_status, view, groups),
                manual_refresh=False,
            )
            notice = None
            self.actions.message = ""
            if action is not None:
                action()
            elif self.show_all:
                self.show_all = False
                self.actions.selected = "all"
            else:
                return 0
        return self.code

    def _groups(self, shown: list[SessionRow], *, more: bool, show_empty: bool) -> list[ActionGroup[str | None]]:
        sessions = self.session_actions.group(
            shown,
            lambda identity: self.actions.run(identity, partial(self._run_session, identity)),
            apply=self.actions.run,
            switch_account=self._run_session,
            show_empty=show_empty,
        )
        groups = [sessions]
        if not self.show_all:
            new = partial(self.actions.run, "new", partial(self._run_session, None))
            groups.insert(0, ActionGroup([Action("new", Cell("New session", mark="add", role="add"), new, enter="Open")]))
        if more:
            groups.append(ActionGroup([Action("all", Cell("Show all", role="side"), self._open_all, enter="Open")]))
        if not self.show_all:
            views = [Action(entry.name, Cell(entry.name, role="hint"), partial(self.actions.run, entry.name, entry.open), enter="Open") for entry in self.entries]
            groups.append(ActionGroup(views, "Legion views"))
        return groups

    def _with_status(self, view: View, groups: list[ActionGroup[str | None]]) -> Page[str | None]:
        with self.status_read:
            issues = self.status.read().data.issues
        count = len(issues)
        self.previews.values["Status"] = Cell(f"{count} {'problem' if count == 1 else 'problems'}" if count else "", role="low")
        if repairs := install_issues(issues, self.command):
            groups = [ActionGroup([repair_row(repairs, self.install)]), *groups]
        return Page(view, groups, color=self.color)

    def _run_session(self, identity: str | None, account: Agent | None = None) -> None:
        self.actions.selected = identity or "new"
        self.code = self.session_actions.launch(identity, self.launch, account)

    def _open_all(self) -> None:
        self.show_all = True
        self.actions.selected = ""
