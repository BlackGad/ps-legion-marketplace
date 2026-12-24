from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING

from legion.cli.reports._report import Reading, report_errors
from legion.core._home import legion_home
from legion.services.guardians._guardian_caller import GuardianCaller
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.sessions._session_store import SessionStore

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.status import StatusReport as StatusData


class StatusReport:
    def __init__(self, repo: Path, home: Path | None, command: str = "legion", *, guardian_store: GuardianStore, session_store: SessionStore) -> None:
        self.guardian_store = guardian_store
        self.session_store = session_store
        self.repo = repo
        self.home = home
        self.command = command

    def read(self, *, check_uv: bool = True) -> Reading[StatusData]:
        from legion.services.repository._repository import RepositoryError
        from legion.services.status import status
        from legion.services.strategy import StrategyError

        with report_errors(RepositoryError, StrategyError, OSError):
            caller = None
            with suppress(ValueError):
                caller = GuardianCaller(legion_home(self.home), os.environ, session_store=self.session_store).find()
            data = status(self.repo, self.home, caller=caller, check_uv=check_uv, guardian_store=self.guardian_store, session_store=self.session_store)
        return Reading(data, messages=data.warnings)

    def view(self, reading: Reading[StatusData]) -> View:
        from legion.cli._status_view import status_view

        return status_view(reading.data, home=legion_home(self.home), legion=self.command)
