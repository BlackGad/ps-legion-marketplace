from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading, report_errors

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.status import StatusReport as StatusData


class StatusReport:
    def __init__(self, repo: Path, home: Path | None, command: str) -> None:
        self.repo = repo
        self.home = home
        self.command = command

    def read(self, *, check_uv: bool = True) -> Reading[StatusData]:
        from legion.services.repository._repository import RepositoryError
        from legion.services.status import status
        from legion.services.strategy import StrategyError

        with report_errors(RepositoryError, StrategyError, OSError):
            data = status(self.repo, self.home) if check_uv else status(self.repo, self.home, check_uv=False)
        return Reading(data, messages=data.warnings)

    def view(self, reading: Reading[StatusData]) -> View:
        from legion.cli._status_view import status_view
        from legion.core._home import legion_home

        return status_view(reading.data, home=legion_home(self.home), legion=self.command)
