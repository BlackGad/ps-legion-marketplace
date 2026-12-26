from dataclasses import replace

from legion.console import Lines, View
from legion.console._page_entry import PageEntry
from legion.console._widget_book import WidgetBook
from legion.console._widget_page import WidgetPage
from legion.console import Cell
from legion.reports._dashboard import DashboardReport
from legion.reports._dashboard_view import dashboard_book


class DashboardPage:
    def __init__(self, report: DashboardReport, *, color: bool, interval: float = 2) -> None:
        self.report = report
        self.color = color
        self.interval = interval

    def show(self) -> None:
        initial = WidgetBook([PageEntry("all", Cell("All work"))], lambda _entry: View([Lines(["Dashboard"])]))
        WidgetPage(initial, self.read, color=self.color, interval=self.interval).show()

    def read(self, project_id: str = "") -> WidgetBook:
        data = self.report.read(project_id=project_id or None).data
        return replace(dashboard_book(data), context=project_id)
