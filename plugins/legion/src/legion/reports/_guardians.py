from __future__ import annotations

from typing import TYPE_CHECKING

from legion.reports._report import Reading, report_errors
from legion.services.stores import Stores

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.guardians._guardian_row import GuardianRow


class GuardiansReport:
    def __init__(self, stores: Stores, command: str) -> None:
        self.stores = stores
        self.command = command

    def read(self) -> Reading[list[GuardianRow]]:
        from legion.services.guardians._guardian_row import guardian_rows

        with report_errors(ValueError):
            return Reading(guardian_rows(self.stores))

    def view(self, reading: Reading[list[GuardianRow]]) -> View:
        from legion.reports._guardian_view import guardian_view

        return guardian_view(reading.data, legion=self.command)
