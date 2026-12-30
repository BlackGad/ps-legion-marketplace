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
from legion.reports._limits_view import DashboardLimits
from legion.reports._report import ReportError
from legion.services.artifacts._address import artifact_address
from legion.services.dashboard._reader import DashboardReader, UnknownDashboardPageError

_PIN_FAILED = "The pin could not be saved. Try again."


class DashboardPage:
    def __init__(self, report: DashboardReport, *, color: bool, interval: float = 2) -> None:
        self.report = report
        self.color = color
        self.limits = DashboardLimits()
        self.interval = interval

    def show(self) -> None:
        initial = WidgetBook([PageEntry("all", Cell("All work"))], lambda _entry: View([Lines(["Dashboard"])]))
        WidgetPage(initial, self.read, color=self.color, interval=self.interval, browse=self.browse, pin=self.pin).show()

    def pin(self, place: str, pinned: bool) -> str:
        address = artifact_address(place)
        if not address or not address[1] or address[2]:
            return _PIN_FAILED
        owner, pack, _ = address
        try:
            DashboardReader(self.report.stores, self.report.letters).packs_of(owner).change(pack, pinned=pinned)
        except (ValueError, OSError):
            return _PIN_FAILED
        return ""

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
        if not place:
            reading = HostClient(ServiceFolder(self.report.stores.home)).dashboard_limits()
            if reading is not None:
                self.limits = self.limits.model_copy(update={"failed": True}) if reading.failed and reading.subscriptions is None else reading
        try:
            book = dashboard_book(self.report.read(place=place).data, limits=self.limits)
        except ReportError as error:
            if not isinstance(error.__cause__, UnknownDashboardPageError):
                raise
            book = dashboard_book(self.report.read().data, limits=self.limits)
            # A run may still name a project whose folder disappeared.
            missing = place if place.startswith("guardian:") else f"project:{place}"
            book = replace(book, entries=[entry for entry in book.entries if entry.id != missing])
        return replace(book, context=place)
