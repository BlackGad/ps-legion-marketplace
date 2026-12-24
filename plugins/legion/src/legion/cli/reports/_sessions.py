from __future__ import annotations

from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading
from legion.services.stores import Stores

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.sessions._session_row import SessionRow


class SessionsReport:
    def __init__(self, stores: Stores, command: str) -> None:
        self.stores = stores
        self.command = command

    def read(self) -> Reading[list[SessionRow]]:
        from legion.services.sessions._session_row import session_rows

        warnings: list[str] = []
        return Reading(session_rows(warnings.append, stores=self.stores), warnings=warnings)

    def view(self, reading: Reading[list[SessionRow]]) -> View:
        from legion.cli._session_view import session_view
        from legion.console import View

        return session_view(reading.data, legion=self.command) if reading.data or not reading.warnings else View([])
