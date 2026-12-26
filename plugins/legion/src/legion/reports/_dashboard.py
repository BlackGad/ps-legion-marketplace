from collections.abc import Callable
from pathlib import Path
from typing import Literal

from legion.console import View
from legion.host._post_refusal import PostRefusalError
from legion.reports._dashboard_view import guardians_view, project_view, projects_view
from legion.reports._report import Reading, report_errors
from legion.services.dashboard._models import Dashboard
from legion.services.dashboard._reader import DashboardReader
from legion.services.post.letters import InboxListing, PostError
from legion.services.stores import Stores

DashboardGroup = Literal["guardian", "project"]


class DashboardReport:
    def __init__(self, stores: Stores, letters: Callable[[], InboxListing], *, by: DashboardGroup = "guardian", project: Path | None = None) -> None:
        self.stores = stores
        self.letters = letters  # The letters that need the owner.
        self.by: DashboardGroup = by
        self.project = project

    def read(self) -> Reading[Dashboard]:
        with report_errors(OSError, ValueError):
            return Reading(DashboardReader(self.stores, self._read_letters).read(self.project))

    def view(self, reading: Reading[Dashboard]) -> View:
        if reading.data.project is not None:
            return project_view(reading.data, reading.data.project)
        return guardians_view(reading.data) if self.by == "guardian" else projects_view(reading.data)

    def _read_letters(self) -> InboxListing:
        try:
            return self.letters()
        except PostRefusalError as error:
            # The service answered, so it is not stopped.
            raise PostError(str(error)) from None
