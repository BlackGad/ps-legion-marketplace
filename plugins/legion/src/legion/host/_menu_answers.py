from collections.abc import Callable
from io import StringIO

from legion.cli._report_output import ReportOutput
from legion.cli.reports._inbox import InboxReport
from legion.cli.reports._limits import LimitsReport
from legion.cli.reports._status import StatusReport
from legion.console import Renderer, View
from legion.core._generated import legion_hint
from legion.services.post import ReportAction
from legion.services.post._inbox_models import InboxListing
from legion.services.stores import Stores

PHONE_WIDTH = 40


class MenuAnswers:
    # The text of Status, Limits and Inbox for a channel: the views of the commands, without colour.

    def __init__(self, stores: Stores, letters: Callable[[], InboxListing]) -> None:
        self.stores = stores
        self.letters = letters

    def text(self, action: ReportAction) -> str:
        output = StringIO()
        Renderer(width=PHONE_WIDTH).write(self.view(action), output)
        return output.getvalue().rstrip()

    def view(self, action: ReportAction) -> View:
        if action == "status":
            return ReportOutput.page_view(StatusReport(self.stores))
        if action == "limits":
            return ReportOutput.page_view(LimitsReport(self.stores.home, command=legion_hint(self.stores.home)))
        return ReportOutput.page_view(InboxReport(self.letters, self.stores.guardians))
