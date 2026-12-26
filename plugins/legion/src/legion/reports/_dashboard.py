from collections.abc import Callable
from pathlib import Path
from typing import Literal

from legion.console import View
from legion.reports._dashboard_view import dashboard_view
from legion.reports._report import Reading, report_errors
from legion.services.dashboard._models import Dashboard
from legion.services.dashboard._reader import DashboardReader
from legion.services.post.letters import InboxListing
from legion.services.stores import Stores

DashboardGroup = Literal["guardian", "project"]


class DashboardReport:
    def __init__(self, stores: Stores, letters: Callable[[], InboxListing], *, by: DashboardGroup = "project", project: Path | None = None) -> None:
        self.stores = stores
        self.letters = letters  # The letters that need the owner.
        self.by: DashboardGroup = by
        self.project = project

    def read(self, *, project_id: str | None = None) -> Reading[Dashboard]:
        with report_errors(OSError, ValueError):
            return Reading(DashboardReader(self.stores, self.letters).read(self.project, project_id=project_id))

    def view(self, reading: Reading[Dashboard]) -> View:
        return dashboard_view(reading.data, by=self.by)
