from __future__ import annotations

from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading
from legion.cli.reports._status import StatusReport

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.status import AccountStatus


class AccountsReport:
    def __init__(self, status: StatusReport) -> None:
        self.status = status

    def read(self) -> Reading[list[AccountStatus]]:
        from legion.cli._status_view import problem_count

        data = self.status.read().data
        note = f"{problem_count(data)} Run legion status to see them." if data.problems else ""
        return Reading(data.accounts, note=note)

    def view(self, reading: Reading[list[AccountStatus]]) -> View:
        from legion.cli._status_view import account_list_piece
        from legion.console import Section, View

        if not reading.data and reading.note:
            return View([])
        return View([*([Section("Accounts")] if reading.data else []), account_list_piece(reading.data)])
