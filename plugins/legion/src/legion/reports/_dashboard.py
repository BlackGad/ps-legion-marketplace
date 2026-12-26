from collections.abc import Callable
from pathlib import Path
from typing import Literal

from legion.console import View
from legion.reports._dashboard_view import guardians_view, project_view, projects_view
from legion.reports._report import Reading, report_errors
from legion.services.dashboard._models import Dashboard
from legion.services.dashboard._reader import DashboardReader
from legion.services.post.letters import InboxListing
from legion.services.stores import Stores

DashboardGroup = Literal["guardian", "project"]


class DashboardReport:
    def __init__(self, stores: Stores, letters: Callable[[], InboxListing], *, by: DashboardGroup = "guardian", project: Path | None = None) -> None:
        self.stores = stores
        self.letters = letters  # The letters that need the owner.
        self.by: DashboardGroup = by
        self.project = project

    def read(self, *, project_id: str | None = None) -> Reading[Dashboard]:
        with report_errors(OSError, ValueError):
            return Reading(DashboardReader(self.stores, self.letters).read(self.project, project_id=project_id))

    def view(self, reading: Reading[Dashboard], *, show_subject: bool = True) -> View:
        if reading.data.project is not None:
            return project_view(reading.data, reading.data.project, show_subject=show_subject)
        return guardians_view(reading.data) if self.by == "guardian" else projects_view(reading.data)
