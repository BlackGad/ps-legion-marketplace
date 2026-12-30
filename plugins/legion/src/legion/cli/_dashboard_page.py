import webbrowser
from dataclasses import replace
from urllib.parse import urlencode

from legion.console import Cell, Lines, View
from legion.console._page_entry import PageEntry
from legion.console._widget_book import WidgetBook
from legion.console._widget_page import WidgetPage
from legion.host._host_client import HostClient
from legion.host._result import Result
from legion.host._service_folder import ServiceFolder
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
        WidgetPage(initial, self.read, color=self.color, interval=self.interval, browse=self.browse).show()

    def browse(self, place: str) -> str:
        url = HostClient(ServiceFolder(self.report.stores.home)).dashboard_url()
        if isinstance(url, Result):
            return url.message
        try:
            if webbrowser.open(f"{url}&{urlencode({'place': place})}"):
                return ""
        except (OSError, webbrowser.Error):
            pass
        return "Could not open the default browser. Check your default browser settings and try again."

    def read(self, place: str = "") -> WidgetBook:
        try:
            book = dashboard_book(self.report.read(place=place).data)
        except ReportError as error:
            if not isinstance(error.__cause__, UnknownDashboardPageError):
                raise
            book = dashboard_book(self.report.read().data)
            # A run may still name a project whose folder disappeared.
            missing = place if place.startswith("guardian:") else f"project:{place}"
            book = replace(book, entries=[entry for entry in book.entries if entry.id != missing])
        return replace(book, context=place)
