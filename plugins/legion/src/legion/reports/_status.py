from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from legion.reports._report import Reading
from legion.core._generated import legion_hint
from legion.services.stores import Stores

if TYPE_CHECKING:
    from legion.console import View
    from legion.services.status._models import Issue, StatusReport as StatusData


def install_issues(issues: list[Issue], command: str) -> list[Issue]:
    return [issue for issue in issues if issue.fix and not issue.fix.needs_person and issue.fix.command == f"{command} install"]


class StatusReport:
    def __init__(self, stores: Stores, command: str | None = None, *, progress: Callable[[str], None] | None = None, test: bool = False) -> None:
        self.stores = stores
        self.command = command or legion_hint(stores.home)
        self.progress = progress
        self.test = test

    def read(self) -> Reading[StatusData]:
        from legion.host._host_client import read_service
        from legion.services.status import status

        data = status(self.stores, read_service, command=self.command, progress=self.progress)
        if self.test:
            from legion.reports import _proofs

            if self.progress:
                self.progress(_proofs.PROGRESS)
            data = data.model_copy(update={"proofs": _proofs.run_proofs(self.stores.home, self.command)})
        return Reading(data)

    def view(self, reading: Reading[StatusData]) -> View:
        from legion.reports._status_view import status_view

        return status_view(reading.data, legion=self.command)
