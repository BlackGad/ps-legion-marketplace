from datetime import UTC, datetime

from legion.cli._inbox_view import guardian_names, inbox_view
from legion.cli.reports._report import Reading, report_errors
from legion.console import View
from legion.host._post_client import PostClient
from legion.services.guardians._guardian_store import GuardianStore
from legion.services.post import PostError
from legion.services.post._inbox_models import InboxListing, InboxRequest


class InboxReport:
    def __init__(self, client: PostClient, guardians: GuardianStore) -> None:
        self.client = client
        self.guardians = guardians

    def read(self) -> Reading[InboxListing]:
        with report_errors(PostError):
            return Reading(self.client.inbox(InboxRequest(action="list"), InboxListing))

    def view(self, reading: Reading[InboxListing]) -> View:
        return inbox_view(reading.data, datetime.now(UTC), guardian_names(self.guardians))
