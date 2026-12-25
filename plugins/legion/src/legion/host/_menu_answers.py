from collections.abc import Callable, Sequence
from io import StringIO

from pydantic import BaseModel

from legion.cli.reports._inbox import InboxReport
from legion.cli.reports._limits import LimitsReport
from legion.cli.reports._report import Report
from legion.cli.reports._status import StatusReport
from legion.console import Renderer, View
from legion.services.post import ReportAction
from legion.services.post._inbox_models import InboxListing
from legion.services.stores import Stores

PHONE_WIDTH = 40


class MenuAnswers:
    # The text of Status, Limits and Inbox for a channel: the views of the commands, without colour and local facts.

    def __init__(self, stores: Stores, letters: Callable[[], InboxListing]) -> None:
        self.stores = stores
        self.letters = letters

    def text(self, action: ReportAction) -> str:
        output = StringIO()
        Renderer(width=PHONE_WIDTH).write(self.view(action), output)
        return output.getvalue().rstrip()

    def view(self, action: ReportAction) -> View:
        if action == "status":
            return self.read(StatusReport(self.stores, chat=True))
        if action == "limits":
            return self.read(LimitsReport(self.stores.home, chat=True))
        return self.read(InboxReport(self.letters, self.stores.guardians))

    @staticmethod
    def read[T: BaseModel | Sequence[BaseModel]](report: Report[T]) -> View:
        # A failed read is not rendered, because its words are for the console.
        return report.view(report.read())
