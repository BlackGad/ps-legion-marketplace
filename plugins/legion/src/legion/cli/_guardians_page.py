from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from filelock import FileLock

from legion.cli._guardian_page import GuardianPage
from legion.cli._guardian_view import GUARDIAN_COLUMNS, guardian_cells
from legion.cli._new_session_page import NewSessionPage
from legion.cli._page_actions import PageActions
from legion.cli.reports._guardians import GuardiansReport
from legion.cli.reports._report import ReportError
from legion.console import (
    Action,
    Cell,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._guardian_row import GuardianRow
from legion.core._guardian_store import create_guardian
from legion.core._home import guardians_lock
from legion.services.channels._guardian_choice import GuardianChoice


class GuardiansPage:
    def __init__(self, home: Path, report: GuardiansReport, guardian: GuardianPage, new_session: NewSessionPage, *, color: bool) -> None:
        self.home = home
        self.report = report
        self.color = color
        self.guardian = guardian
        self.new_session = new_session

    def show(self) -> None:
        state = PageActions()
        while True:
            try:
                rows = self.report.read().data
            except ReportError as error:
                rows = []
                state.message = str(error)
            now = datetime.now(UTC)
            actions = []
            for index, row in enumerate(rows):
                name, *details = guardian_cells(row, now)[1:]
                if not name.text:
                    name = replace(name, text=row.id)
                if row.problem is not None:
                    name = replace(name, below=[Cell("Needs repair", role="muted")])
                next_row = rows[index + 1] if index + 1 < len(rows) else rows[index - 1] if index else None
                shortcuts = [
                    Action("rename", Cell("Rename", role="hint"), partial(state.run, row.id, partial(self.guardian.rename, row.id)), key="r"),
                    Action("delete", Cell("Delete", role="danger"), partial(state.run, row.id, partial(self._delete, row, next_row)), key="x"),
                ]
                actions.append(Action(row.id, name, partial(state.run, row.id, partial(self._open, row.id, next_row)), details, enter="Open", shortcuts=shortcuts))
            groups = [
                ActionGroup(actions, "Guardians", columns=GUARDIAN_COLUMNS[1:], empty="No Guardians yet.", compact_columns=[0, 1, 2], separate_rows=True),
                ActionGroup([Action("+new", Cell("New Guardian", mark="add", role="add"), partial(state.run, "+new", self._create), enter="Create")]),
            ]
            action = Page(View([], note=Cell(state.message, role="danger") if state.message else ""), groups, color=self.color).choose(first=False, selected=state.selected)
            if action is None:
                return
            action()

    def _open(self, guardian: str, next_row: GuardianRow | None) -> str | None:
        if self.guardian.show(guardian):
            return next_row.id if next_row is not None else "+new"
        return None

    def _delete(self, row: GuardianRow, next_row: GuardianRow | None) -> str | None:
        if self.guardian.delete(row.id, row.name or row.id):
            return next_row.id if next_row is not None else "+new"
        return None

    def _create(self) -> str | None:
        def finish(choice: GuardianChoice, _first: bool) -> str:
            assert choice.identity is not None
            assert choice.profile is not None
            with FileLock(guardians_lock(self.home)):
                create_guardian(self.home, choice.identity, choice.profile)
            return choice.id

        return self.new_session.ask_identity(None, finish, first=False, heading="New Guardian")
