from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading, report_errors

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.guardians._guardian_row import GuardianRow


class GuardiansReport:
    def __init__(self, home: Path, command: str) -> None:
        self.home = home
        self.command = command

    def read(self) -> Reading[list[GuardianRow]]:
        from legion.services.guardians._guardian_row import guardian_rows

        with report_errors(ValueError):
            return Reading(guardian_rows(self.home))

    def view(self, reading: Reading[list[GuardianRow]]) -> View:
        from legion.cli._guardian_view import guardian_view

        return guardian_view(reading.data, legion=self.command)
