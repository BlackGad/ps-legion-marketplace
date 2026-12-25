from concurrent.futures import Future

from legion.cli._report_output import ReportOutput
from legion.cli.reports._report import Report
from legion.console import Section, View
from legion.console._page import Page


class ReportPage:
    # One report under its name. A read still running is shown again, not started twice.

    def __init__(self, name: str, report: Report, *, color: bool) -> None:
        self.name = name
        self.report = report
        self.color = color
        self.pending: Future[View] | None = None

    def show(self) -> None:
        running = self.pending if self.pending is not None and not self.pending.done() else None
        self.pending = Page(View([Section(self.name)]), color=self.color).show(self._view, pending=running)

    def _view(self) -> View:
        view = ReportOutput.page_view(self.report)
        pieces = list(view.pieces)
        for index, piece in enumerate(pieces):
            if isinstance(piece, Section):
                if piece == Section(self.name):
                    del pieces[index]
                break
        return View(pieces, note=view.note)
