from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading, report_errors
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.stores import Stores

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.status import StatusReport as StatusData


class StatusReport:
    def __init__(self, repo: Path, stores: Stores, command: str = "legion") -> None:
        self.stores = stores
        self.repo = repo
        self.command = command

    def read(self, *, check_uv: bool = True) -> Reading[StatusData]:
        from legion.services.repository._repository import RepositoryError
        from legion.services.status import status
        from legion.services.strategy import StrategyError

        with report_errors(RepositoryError, StrategyError, OSError):
            caller = None
            with suppress(ValueError):
                caller = GuardianCaller(self.stores.sessions, os.environ).find()
            data = status(self.repo, self.stores, caller=caller, check_uv=check_uv)
        return Reading(data, messages=data.warnings)

    def view(self, reading: Reading[StatusData]) -> View:
        from legion.cli._status_view import status_view

        return status_view(reading.data, home=self.stores.home, legion=self.command)
