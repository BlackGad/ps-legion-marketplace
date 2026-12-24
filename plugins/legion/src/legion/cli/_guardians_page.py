from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from legion.cli._guardian_page import GuardianPage
from legion.cli._guardian_view import GUARDIAN_COLUMNS, guardian_cells
from legion.cli._new_session_page import NewSessionPage
from legion.cli.reports._guardians import GuardiansReport
from legion.cli.reports._report import ReportError
from legion.console import (
    Action,
    Cell,
    Section,
    View,
)
from legion.console._action_group import ActionGroup
from legion.console._page import Page
from legion.core._guardian_row import GuardianRow
from legion.core._guardian_store import create_guardian, read_guardian
from legion.core._settings_io import SettingsError
from legion.services.channels._guardian_choice import GuardianChoice


class GuardiansPage:
    def __init__(self, home: Path, report: GuardiansReport, *, color: bool) -> None:
        self.home = home
        self.report = report
        self.color = color
        self.guardian = GuardianPage(home, color=color)

    def show(self) -> None:
        selected = ""
        message = ""

        def apply(key: str, run: Callable[[], str | None]) -> None:
            nonlocal selected, message
            selected = key
            try:
                selected = run() or key
            except (OSError, SettingsError, ValueError) as error:
                message = str(error)

        while True:
            try:
                rows = self.report.read().data
            except ReportError as error:
                rows = []
                message = str(error)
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
                    Action("rename", Cell("Rename", role="hint"), partial(apply, row.id, partial(self._rename, row)), key="r"),
                    Action("delete", Cell("Delete", role="danger"), partial(apply, row.id, partial(self._delete, row, next_row)), key="x"),
                ]
                actions.append(Action(row.id, name, partial(apply, row.id, partial(self._open, row, next_row)), details, enter="Open", shortcuts=shortcuts))
            groups = [
                ActionGroup(actions, columns=GUARDIAN_COLUMNS[1:], empty="No Guardians yet.", compact_columns=[0, 1, 2], separate_rows=True),
                ActionGroup([Action("+new", Cell(" New Guardian", mark="add", role="add"), partial(apply, "+new", self._create), enter="Create")]),
            ]
            action = Page(View([Section("Guardians")], note=Cell(message, role="danger") if message else ""), groups, color=self.color).choose(first=False, selected=selected)
            if action is None:
                return
            message = ""
            action()

    def _open(self, row: GuardianRow, next_row: GuardianRow | None) -> str | None:
        if self.guardian.show(row):
            return next_row.id if next_row is not None else "+new"
        return None

    def _rename(self, row: GuardianRow) -> None:
        guardian = read_guardian(self.home, row.id)
        if guardian is None:
            raise ValueError(f"{row.id}/guardian.json is missing.")
        self.guardian.rename(guardian)

    def _delete(self, row: GuardianRow, next_row: GuardianRow | None) -> str | None:
        if self.guardian.delete(row.id, row.name or row.id):
            return next_row.id if next_row is not None else "+new"
        return None

    def _create(self) -> str | None:
        def finish(choice: GuardianChoice, _first: bool) -> str:
            assert choice.identity is not None
            assert choice.profile is not None
            create_guardian(self.home, choice.identity, choice.profile)
            return choice.id

        return NewSessionPage(self.home, color=self.color).ask_identity(None, finish, first=False, heading="New Guardian")
