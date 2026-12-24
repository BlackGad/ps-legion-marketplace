from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.sessions._session_row import SessionRow


class SessionsReport:
    def __init__(self, home: Path, command: str) -> None:
        self.home = home
        self.command = command

    def read(self) -> Reading[list[SessionRow]]:
        from legion.services.sessions._session_row import session_rows

        warnings: list[str] = []
        return Reading(session_rows(self.home, warnings.append), warnings=warnings)

    def view(self, reading: Reading[list[SessionRow]]) -> View:
        from legion.cli._session_view import session_view
        from legion.console import View

        return session_view(reading.data, legion=self.command) if reading.data or not reading.warnings else View([])
