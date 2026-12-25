from collections.abc import Callable
from datetime import UTC, datetime

from legion.reports._inbox_view import guardian_names, inbox_view
from legion.reports._report import Reading, report_errors
from legion.console import View
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post import PostError
from legion.services.post._inbox_models import InboxListing


class InboxReport:
    def __init__(self, letters: Callable[[], InboxListing], guardians: GuardianStore) -> None:
        self.letters = letters  # The letters that need the owner.
        self.guardians = guardians

    def read(self) -> Reading[InboxListing]:
        with report_errors(PostError):
            return Reading(self.letters())

    def view(self, reading: Reading[InboxListing]) -> View:
        return inbox_view(reading.data, datetime.now(UTC), guardian_names(self.guardians))
