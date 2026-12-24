from __future__ import annotations

import os
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading, report_errors
from legion.core._guardian_caller import GuardianCaller
from legion.core._home import legion_home

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.status import StatusReport as StatusData


class StatusReport:
    def __init__(self, repo: Path, home: Path | None, command: str = "legion", *, environment: Mapping[str, str] = os.environ) -> None:
        self.repo = repo
        self.home = home
        self.command = command
        # Where the calling Guardian is looked up; an empty one reads for no Guardian.
        self.environment = environment

    def read(self, *, check_uv: bool = True) -> Reading[StatusData]:
        from legion.services.repository._repository import RepositoryError
        from legion.services.status import status
        from legion.services.strategy import StrategyError

        with report_errors(RepositoryError, StrategyError, OSError):
            caller = None
            with suppress(ValueError):
                caller = GuardianCaller(legion_home(self.home), self.environment).find()
            data = status(self.repo, self.home, caller=caller, check_uv=check_uv)
        return Reading(data, messages=data.warnings)

    def view(self, reading: Reading[StatusData]) -> View:
        from legion.cli._status_view import status_view

        return status_view(reading.data, home=legion_home(self.home), legion=self.command)
