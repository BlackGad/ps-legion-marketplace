from dataclasses import replace

from legion.console import Cell, Lines, View
from legion.console._page_entry import PageEntry
from legion.console._widget_book import WidgetBook
from legion.console._widget_page import WidgetPage
from legion.reports._dashboard import DashboardReport
from legion.reports._dashboard_view import dashboard_book
from legion.reports._report import ReportError
from legion.services.dashboard._reader import UnknownDashboardPageError


class DashboardPage:
    def __init__(self, report: DashboardReport, *, color: bool, interval: float = 2) -> None:
        self.report = report
        self.color = color
        self.interval = interval

    def show(self) -> None:
        initial = WidgetBook([PageEntry("all", Cell("All work"))], lambda _entry: View([Lines(["Dashboard"])]))
        WidgetPage(initial, self.read, color=self.color, interval=self.interval).show()

    def read(self, place: str = "") -> WidgetBook:
        try:
            data = self.report.read(place=place).data
        except ReportError as error:
            if not isinstance(error.__cause__, UnknownDashboardPageError):
                raise
            data = self.report.read().data
        return replace(dashboard_book(data), context=place)
